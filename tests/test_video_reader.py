import weakref

import cv2
import numpy as np
import pytest

from aniseek.config import config
from aniseek.core.sources.opencv import OpenCVVideoSource
from aniseek.core.video_reader import (
    Direction,
    ForwardReader,
    ReverseReader,
    VideoReader,
)
from tests.uteis import MyVideoCapture


@pytest.fixture
def mock_video_capture():
    return MyVideoCapture()


@pytest.fixture
def synthetic_cap(tmp_path, monkeypatch, mock_video_capture):
    dummy_video = tmp_path / "video.mp4"
    dummy_video.touch()
    monkeypatch.setattr(
        "aniseek.core.sources.opencv.cv2.VideoCapture",
        lambda _: mock_video_capture,
    )
    return OpenCVVideoSource(dummy_video)


@pytest.mark.parametrize(
    ("start", "end", "step", "expected_ids"),
    [
        (0, 10, 1, list(range(0, 10, 1))),
        (10, 30, 2, list(range(10, 30, 2))),
        (0, 5, 1, list(range(0, 5, 1))),
    ],
    ids=["slice_0_10_step1", "slice_10_30_step2", "slice_0_5_step1"],
)
def test_forward_reader_slice(synthetic_cap, start, end, step, expected_ids):
    """Valida leitura direta fatiada com diferentes parâmetros de start, end e step."""
    reader = ForwardReader(
        synthetic_cap,
        start=start,
        end=end,
        step=step,
        buffersize=5,
    )

    result_ids = [reader.frame_id for _, _ in reader]
    reader.close()

    assert result_ids == expected_ids


def test_forward_reader_explicit_frames(synthetic_cap):
    """Valida leitura direta informando lista explícita de frames arbitrários."""
    target_frames = [2, 5, 11, 24, 37]
    reader = ForwardReader(
        synthetic_cap,
        frames=target_frames,
        buffersize=5,
    )

    result_ids = [reader.frame_id for _, _ in reader]
    reader.close()

    assert result_ids == target_frames


def test_forward_reader_is_task_complete_on_finish(synthetic_cap):
    """Verifica se a propriedade is_task_complete retorna True após consumir todos os frames."""
    reader = ForwardReader(
        synthetic_cap,
        start=0,
        end=4,
        step=1,
        buffersize=5,
    )

    _ = list(reader)
    is_complete = reader.is_task_complete
    extra_read_status, extra_frame = reader.read()
    reader.close()

    assert is_complete is True
    assert extra_read_status is False
    assert extra_frame is None


def test_forward_reader_empty_slice(synthetic_cap):
    """Verifica comportamento do leitor direto com intervalo vazio."""
    reader = ForwardReader(
        synthetic_cap,
        start=10,
        end=10,
        buffersize=5,
    )

    is_complete = reader.is_task_complete
    ret, frame = reader.read()
    reader.close()

    assert is_complete is True
    assert ret is False
    assert frame is None


@pytest.mark.parametrize(
    ("start", "end", "step", "expected_ids"),
    [
        (0, 10, 1, list(reversed(range(0, 10, 1)))),
        (10, 30, 2, list(reversed(range(10, 30, 2)))),
        (0, 5, 1, list(reversed(range(0, 5, 1)))),
    ],
    ids=["reverse_0_10_step1", "reverse_10_30_step2", "reverse_0_5_step1"],
)
def test_reverse_reader_slice(synthetic_cap, start, end, step, expected_ids):
    """Valida leitura reversa fatiada em ordem decrescente."""
    reader = ReverseReader(
        synthetic_cap,
        start=start,
        end=end,
        step=step,
        buffersize=5,
    )

    result_ids = [reader.frame_id for _, _ in reader]
    reader.close()

    assert result_ids == expected_ids


def test_reverse_reader_explicit_frames(synthetic_cap):
    """Valida leitura reversa com lista explícita de frames em ordem decrescente."""
    target_frames = [3, 8, 15, 29]
    reader = ReverseReader(
        synthetic_cap,
        frames=target_frames,
        buffersize=5,
    )

    result_ids = [reader.frame_id for _, _ in reader]
    reader.close()

    assert result_ids == list(reversed(target_frames))


def test_reverse_reader_is_task_complete_on_finish(synthetic_cap):
    """Verifica se is_task_complete retorna True após término da leitura reversa."""
    reader = ReverseReader(
        synthetic_cap,
        start=0,
        end=4,
        step=1,
        buffersize=5,
    )

    _ = list(reader)
    is_complete = reader.is_task_complete
    extra_read_status, extra_frame = reader.read()
    reader.close()

    assert is_complete is True
    assert extra_read_status is False
    assert extra_frame is None


def test_video_reader_initial_forward(synthetic_cap):
    """Valida VideoReader inicializado com avanço padrão."""
    with VideoReader(synthetic_cap, start=0, end=5, buffersize=5) as reader:
        result_ids = [reader.frame_id for _, _ in reader]

    assert result_ids == [0, 1, 2, 3, 4]


def test_direction_enum_values():
    """Valida se o enum Direction possui os valores esperados e é compatível com string."""
    assert Direction.FORWARD == "forward"
    assert Direction.REVERSE == "reverse"
    assert isinstance(Direction.FORWARD, str)


def test_video_reader_initial_reverse(synthetic_cap):
    """Valida VideoReader inicializado em modo reverso usando Direction.REVERSE."""
    with VideoReader(
        synthetic_cap,
        start=0,
        end=5,
        direction=Direction.REVERSE,
        buffersize=5,
    ) as reader:
        initial_dir = reader.direction
        result_ids = [reader.frame_id for _, _ in reader]

    assert initial_dir == Direction.REVERSE
    assert result_ids == [4, 3, 2, 1, 0]


def test_video_reader_direction_swapping(synthetic_cap):
    """Valida troca dinâmica de direção entre proceed e rewind e propriedade direction."""
    with VideoReader(synthetic_cap, start=0, end=10, buffersize=5) as reader:
        ret_1, _ = reader.read()
        f1 = reader.frame_id
        ret_2, _ = reader.read()
        f2 = reader.frame_id

        reader.rewind()
        is_rev = reader.is_reverse
        dir_rev = reader.direction
        ret_3, _ = reader.read()
        f3 = reader.frame_id

        reader.proceed()
        is_fwd = reader.is_forward
        dir_fwd = reader.direction
        ret_4, _ = reader.read()
        f4 = reader.frame_id

    assert f1 == 0
    assert f2 == 1
    assert is_rev is True
    assert dir_rev == Direction.REVERSE
    assert f3 == 1
    assert is_fwd is True
    assert dir_fwd == Direction.FORWARD
    assert f4 == 1


def test_forward_reader_continues_on_none_frame(synthetic_cap, mock_video_capture):
    """Verifica se o iterador continua até o término da tarefa mesmo quando um frame falha."""
    mock_video_capture.frames[2] = None

    with ForwardReader(synthetic_cap, start=0, end=5, buffersize=5) as reader:
        results = [(ret, f is not None, reader.frame_id) for ret, f in reader]
        is_complete = reader.is_task_complete

    expected = [
        (True, True, 0),
        (True, True, 1),
        (False, False, 2),
        (True, True, 3),
        (True, True, 4),
    ]
    assert results == expected
    assert is_complete is True


def test_reader_with_time_string_range(synthetic_cap):
    """Valida inicialização do leitor passando strings de tempo MM:SS para start e end."""
    with ForwardReader(synthetic_cap, start="00:01", end="00:02", buffersize=5) as reader:
        frame_ids = reader.frame_ids

    assert frame_ids == list(range(24, 48))


def test_reader_with_float_seconds_range(synthetic_cap):
    """Valida inicialização do leitor passando segundos float para start e end."""
    with ForwardReader(synthetic_cap, start=0.5, end=1.5, buffersize=5) as reader:
        frame_ids = reader.frame_ids

    assert frame_ids == list(range(12, 36))


def test_forward_reader_set_frame(synthetic_cap):
    """Valida reposicionamento do cursor de leitura no ForwardReader via set_frame."""
    with ForwardReader(synthetic_cap, start=0, end=20, buffersize=5) as reader:
        reader.read()
        reader.read()
        reader.set_frame(10)
        reader.read()
        target_id = reader.frame_id

    assert target_id == 10


def test_video_reader_set_frame_forward(synthetic_cap):
    """Valida reposicionamento do cursor no VideoReader em modo avanço via set_frame."""
    with VideoReader(synthetic_cap, start=0, end=20, buffersize=5) as reader:
        reader.read()
        reader.set_frame(14)
        reader.read()
        target_id = reader.frame_id

    assert target_id == 14


def test_video_reader_set_bounds(synthetic_cap):
    """Valida redefinição dinâmica dos limites de fatiamento via set_bounds."""
    with VideoReader(synthetic_cap, start=0, end=20, buffersize=5) as reader:
        reader.read()
        reader.set_bounds(5, 10)
        reader.set_frame(5)
        remaining = [reader.frame_id for _, _ in reader]

    assert remaining == [5, 6, 7, 8, 9]


def test_reader_raises_on_invalid_source_type():
    """Verifica se TypeError é levantado ao instanciar leitor com objeto que não é IFrameSource."""
    with pytest.raises(TypeError):
        ForwardReader("video.mp4")

    with pytest.raises(TypeError):
        VideoReader(123)


def test_video_reader_from_default_video(tmp_path, monkeypatch, mock_video_capture):
    """Valida instanciação via from_default para arquivo de vídeo."""
    dummy_video = tmp_path / "video.mp4"
    dummy_video.touch()
    monkeypatch.setattr(
        "aniseek.core.sources.opencv.cv2.VideoCapture",
        lambda _: mock_video_capture,
    )

    with VideoReader.from_default(dummy_video, start=0, end=5, buffersize=5) as reader:
        assert isinstance(reader.source, OpenCVVideoSource)
        frames = [reader.frame_id for _, _ in reader]

    assert frames == [0, 1, 2, 3, 4]


def test_video_reader_from_default_images(tmp_path):
    """Valida instanciação via from_default para diretório de imagens."""
    img_dir = tmp_path / "frames"
    img_dir.mkdir()
    for i in range(5):
        img = np.full((10, 10, 3), i * 20, dtype=np.uint8)
        cv2.imwrite(str(img_dir / f"f_{i:02d}.png"), img)

    with VideoReader.from_default(img_dir, start=0, end=5, buffersize=5) as reader:
        frames = [reader.frame_id for _, _ in reader]

    assert frames == [0, 1, 2, 3, 4]


def test_video_reader_from_default_uses_global_config(tmp_path, monkeypatch, mock_video_capture):
    """from_default respeita buffersize global quando nao fornecido explicitamente."""
    dummy_video = tmp_path / "video.mp4"
    dummy_video.touch()
    monkeypatch.setattr(
        "aniseek.core.sources.opencv.cv2.VideoCapture",
        lambda _: mock_video_capture,
    )

    with config(buffersize=15):
        with VideoReader.from_default(dummy_video, start=0, end=5) as reader:
            assert reader.buffersize == 15
            assert reader.source.buffersize == 15


@pytest.mark.parametrize(
    ("input_buffersize", "expected_right", "expected_left"),
    [
        (10, 24, 72),
        (60, 60, 180),
    ],
    ids=["buffersize_smaller_than_fps", "buffersize_larger_than_fps"],
)
def test_video_reader_adaptive_buffersize(
    synthetic_cap, input_buffersize, expected_right, expected_left
):
    """Calcula buffersize adaptativo respeitando o FPS da fonte e proporcao 3x para ré."""
    with VideoReader(synthetic_cap, start=0, end=5, buffersize=input_buffersize) as reader:
        assert reader.buffersize_right == expected_right
        assert reader.buffersize_left == expected_left
        assert reader.buf_right.buffersize == expected_right
        assert reader.buf_left.buffersize == expected_left


def test_forward_reader_adaptive_buffersize(synthetic_cap):
    """Calcula buffersize_right com piso no FPS da fonte de video."""
    with ForwardReader(synthetic_cap, start=0, end=5, buffersize=10) as reader:
        assert reader.buffersize_right == 24
        assert reader.buffer.buffersize == 24


def test_reverse_reader_adaptive_buffersize(synthetic_cap):
    """Calcula buffersize_left com piso em 3x o FPS da fonte de video."""
    with ReverseReader(synthetic_cap, start=0, end=5, buffersize=10) as reader:
        assert reader.buffersize_left == 72
        assert reader.buffer.buffersize == 72


def test_video_reader_eof_adjustment_closes_without_deadlock(tmp_path, monkeypatch):
    """Verifica encerramento limpo sem deadlock quando o backend ajusta o frame_count no EOF."""
    dummy_file = tmp_path / "truncated.mp4"
    dummy_file.touch()

    class TruncatedCap(MyVideoCapture):
        def read(self, image=None):
            if self.index >= 98:
                return False, None
            return super().read(image)

        def grab(self) -> bool:
            if self.index >= 98:
                return False
            return super().grab()

    mock_cap = TruncatedCap(isopened=True, frame_count=100)
    monkeypatch.setattr("cv2.VideoCapture", lambda _: mock_cap)

    source = OpenCVVideoSource(dummy_file)
    with VideoReader(source, start=90, buffersize=5) as reader:
        read_frames = [reader.frame_id for _, _ in reader]
        is_complete = reader.is_task_complete
        extra_ret, extra_frame = reader.read()

    assert read_frames == list(range(90, 98))
    assert is_complete is True
    assert extra_ret is False
    assert extra_frame is None


def test_video_reader_reverse_close_releases_threads_before_source(synthetic_cap):
    """Encerra VideoReader em modo reverso aguardando termino de threads antes de liberar fonte."""
    with VideoReader(synthetic_cap, start=0, end=50, direction=Direction.REVERSE, buffersize=10) as reader:
        first_ret, first_frame = reader.read()
        second_ret, second_frame = reader.read()
        is_opened_during = synthetic_cap.is_opened()

    assert first_ret is True
    assert second_ret is True
    assert is_opened_during is True
    assert synthetic_cap.is_opened() is False


def test_video_reader_close_purges_buffers_and_breaks_circular_references(tmp_path, monkeypatch, mock_video_capture):
    """Descarta buffers e quebra referencias circulares ao encerrar VideoReader."""
    dummy_video = tmp_path / "video.mp4"
    dummy_video.touch()
    monkeypatch.setattr("cv2.VideoCapture", lambda _: mock_video_capture)
    reader = VideoReader.from_default(dummy_video, start=0, end=50, buffersize=10)
    reader.read()
    w_reader = weakref.ref(reader)
    w_source = weakref.ref(reader.source)
    w_buf_r = weakref.ref(reader.buf_right)
    w_buf_l = weakref.ref(reader.buf_left)

    reader.close()
    del reader

    assert w_reader() is None
    assert w_source() is None
    assert w_buf_r() is None
    assert w_buf_l() is None


@pytest.mark.parametrize(
    "reader_cls",
    [ForwardReader, ReverseReader, VideoReader],
    ids=["forward_reader", "reverse_reader", "video_reader"],
)
def test_video_readers_expose_source_size(synthetic_cap, reader_cls):
    """Valida se leitores de vídeo expõem a propriedade size da fonte."""
    reader = reader_cls(synthetic_cap)
    size = reader.size
    reader.close()

    assert size == (640, 480)


def test_video_reader_lazy_auto_start_on_read(synthetic_cap):
    """Aciona a leitura sob demanda no primeiro read quando lazy for verdadeiro."""
    with VideoReader(synthetic_cap, start=0, end=5, buffersize=10, lazy=True) as reader:
        assert reader.lazy is True
        ret, frame = reader.read()
        assert ret is True
        assert frame is not None
        assert reader.frame_id == 0


def test_video_reader_lazy_manual_start(synthetic_cap):
    """Inicia a coleta explicitamente via metodo start em modo lazy."""
    with VideoReader(synthetic_cap, start=0, end=5, buffersize=10, lazy=True) as reader:
        reader.start()
        ret, frame = reader.read()
        assert ret is True
        assert frame is not None
        assert reader.frame_id == 0


def test_forward_reader_lazy(synthetic_cap):
    """Valida leitura sequencial direta inicializada com lazy verdadeiro."""
    with ForwardReader(synthetic_cap, start=0, end=5, buffersize=10, lazy=True) as reader:
        assert reader.lazy is True
        ret, frame = reader.read()
        assert ret is True
        assert frame is not None
        assert reader.frame_id == 0


def test_reverse_reader_lazy(synthetic_cap):
    """Valida leitura sequencial reversa inicializada com lazy verdadeiro."""
    with ReverseReader(synthetic_cap, start=0, end=5, buffersize=10, lazy=True) as reader:
        assert reader.lazy is True
        ret, frame = reader.read()
        assert ret is True
        assert frame is not None
        assert reader.frame_id == 4


def test_video_reader_from_default_lazy(tmp_path, monkeypatch, mock_video_capture):
    """Construtor from_default repassa o parametro lazy corretamente."""
    dummy_video = tmp_path / "video.mp4"
    dummy_video.touch()
    monkeypatch.setattr(
        "aniseek.core.sources.opencv.cv2.VideoCapture",
        lambda _: mock_video_capture,
    )

    with VideoReader.from_default(dummy_video, start=0, end=5, lazy=True) as reader:
        assert reader.lazy is True
        ret, frame = reader.read()
        assert ret is True
        assert frame is not None
        assert reader.frame_id == 0


def test_video_reader_clear(synthetic_cap):
    """Esvazia os buffers em memoria de ambas as direcoes no VideoReader."""
    with VideoReader(synthetic_cap, start=0, end=10, buffersize=10) as reader:
        reader.read()
        reader.clear()
        assert len(reader.buf_right._buffer._primary) == 0
        assert len(reader.buf_left._buffer._primary) == 0
        assert reader.frame_id is None


def test_forward_reader_clear(synthetic_cap):
    """Esvazia os frames armazenados no buffer do ForwardReader."""
    with ForwardReader(synthetic_cap, start=0, end=10, buffersize=10) as reader:
        reader.read()
        reader.clear()
        assert len(reader.buffer._buffer._primary) == 0


def test_reverse_reader_clear(synthetic_cap):
    """Esvazia os frames armazenados no buffer do ReverseReader."""
    with ReverseReader(synthetic_cap, start=0, end=10, buffersize=10) as reader:
        reader.read()
        reader.clear()
        assert len(reader.buffer._buffer._primary) == 0


@pytest.mark.parametrize(
    ("new_size", "expected_right"),
    [
        (50, 50),
        (10, 24),
    ],
    ids=["grow_above_fps_floor", "shrink_clamped_to_fps_floor"],
)
def test_forward_reader_resize(synthetic_cap, new_size, expected_right):
    """Redimensiona ForwardReader dinamicamente respeitando o piso de FPS e continuidade."""
    with ForwardReader(synthetic_cap, start=0, end=60, buffersize=30) as reader:
        first_ids = []
        for _ in range(5):
            reader.read()
            first_ids.append(reader.frame_id)
        reader.resize(new_size)
        after_right = reader.buffersize_right
        after_buf_size = reader.buffer.buffersize
        next_ids = []
        for _ in range(5):
            reader.read()
            next_ids.append(reader.frame_id)

    assert after_right == expected_right
    assert after_buf_size == expected_right
    assert first_ids == [0, 1, 2, 3, 4]
    assert next_ids == [5, 6, 7, 8, 9]


@pytest.mark.parametrize(
    ("new_size", "expected_left"),
    [
        (40, 120),
        (10, 72),
    ],
    ids=["grow_above_3x_fps_floor", "shrink_clamped_to_3x_fps_floor"],
)
def test_reverse_reader_resize(synthetic_cap, new_size, expected_left):
    """Redimensiona ReverseReader dinamicamente respeitando o piso de 3x FPS."""
    with ReverseReader(synthetic_cap, start=0, end=150, buffersize=30, lazy=True) as reader:
        reader.resize(new_size)
        after_left = reader.buffersize_left
        after_buf_size = reader.buffer.buffersize
        ret, _ = reader.read()
        first_id = reader.frame_id

    assert after_left == expected_left
    assert after_buf_size == expected_left
    assert ret is True
    assert first_id == 149


@pytest.mark.parametrize(
    ("kwargs", "expected_right", "expected_left"),
    [
        ({"buffersize": 50}, 50, 150),
        ({"buffersize": 10}, 24, 72),
        ({"buffersize_right": 45}, 45, 90),
        ({"buffersize_left": 140}, 30, 140),
        ({"buffersize_right": 45, "buffersize_left": 140}, 45, 140),
    ],
    ids=[
        "resize_both_above_floor",
        "resize_both_clamped_to_floor",
        "resize_only_right",
        "resize_only_left",
        "resize_right_and_left_explicitly",
    ],
)
def test_video_reader_resize(synthetic_cap, kwargs, expected_right, expected_left):
    """Redimensiona VideoReader dinamicamente respeitando pisos e ajustes independentes."""
    with VideoReader(synthetic_cap, start=0, end=60, buffersize=30) as reader:
        reader.read()
        reader.resize(**kwargs)
        actual_right = reader.buffersize_right
        actual_left = reader.buffersize_left
        buf_right_size = reader.buf_right.buffersize
        buf_left_size = reader.buf_left.buffersize
        ret, _ = reader.read()
        second_id = reader.frame_id

    assert actual_right == expected_right
    assert actual_left == expected_left
    assert buf_right_size == expected_right
    assert buf_left_size == expected_left
    assert ret is True
    assert second_id == 1


@pytest.mark.parametrize(
    "reader_cls",
    [ForwardReader, ReverseReader, VideoReader],
    ids=["forward_reader", "reverse_reader", "video_reader"],
)
def test_readers_resize_raises_on_non_positive_size(synthetic_cap, reader_cls):
    """Levanta ValueError ao tentar redimensionar leitores com valor menor que 1."""
    with reader_cls(synthetic_cap, start=0, end=10, lazy=True) as reader:
        with pytest.raises(ValueError):
            reader.resize(0)


@pytest.mark.parametrize(
    ("limit", "step", "expected_buffered_ids"),
    [
        (1, 1, [0]),
        (5, 1, [0, 1, 2, 3, 4]),
        (3, 5, [0, 5, 10]),
    ],
    ids=["limit_1", "limit_5_step_1", "limit_3_step_5"],
)
def test_forward_reader_start_with_limit(synthetic_cap, limit, step, expected_buffered_ids):
    """Pre-carrega exatamente limit frames no ForwardReader sem alterar buffersize_right."""
    with ForwardReader(synthetic_cap, start=0, end=50, step=step, buffersize=10, lazy=True) as reader:
        reader.start(limit=limit)
        reader.buffer._buffer.wait_task()
        reader.buffer._buffer.unqueue()
        buffered_ids = [item[0] for item in reader.buffer._buffer._primary]
        preserved_size = reader.buffersize_right
        ret, _ = reader.read()
        first_id = reader.frame_id

    assert buffered_ids == expected_buffered_ids
    assert preserved_size == 24
    assert ret is True
    assert first_id == 0


@pytest.mark.parametrize(
    ("limit", "step", "expected_buffered_ids"),
    [
        (1, 1, [49]),
        (5, 1, [49, 48, 47, 46, 45]),
        (3, 5, [45, 40, 35]),
    ],
    ids=["limit_1", "limit_5_step_1", "limit_3_step_5"],
)
def test_reverse_reader_start_with_limit(synthetic_cap, limit, step, expected_buffered_ids):
    """Pre-carrega exatamente limit frames no ReverseReader sem alterar buffersize_left."""
    with ReverseReader(synthetic_cap, start=0, end=50, step=step, buffersize=10, lazy=True) as reader:
        reader.start(limit=limit)
        reader.buffer._buffer.wait_task()
        reader.buffer._buffer.unqueue()
        buffered_ids = [item[0] for item in reader.buffer._buffer._primary]
        preserved_size = reader.buffersize_left
        ret, _ = reader.read()
        first_id = reader.frame_id

    assert buffered_ids == expected_buffered_ids
    assert preserved_size == 72
    assert ret is True
    assert first_id == expected_buffered_ids[0]


@pytest.mark.parametrize(
    ("direction", "expected_ids"),
    [
        (Direction.FORWARD, [0, 1, 2, 3, 4]),
        (Direction.REVERSE, [49, 48, 47, 46, 45]),
    ],
    ids=["forward_active_only", "reverse_active_only"],
)
def test_video_reader_start_with_limit_preloads_only_active_direction(
    synthetic_cap, direction, expected_ids
):
    """Pre-carrega apenas limit frames na direcao ativa do VideoReader mantendo master vazio."""
    with VideoReader(
        synthetic_cap,
        start=0,
        end=50,
        direction=direction,
        buffersize=10,
        lazy=True,
    ) as reader:
        reader.start(limit=5)
        reader.servant._buffer.wait_task()
        reader.servant._buffer.unqueue()
        servant_ids = [item[0] for item in reader.servant._buffer._primary]
        master_len = len(reader.master)
        right_size = reader.buffersize_right
        left_size = reader.buffersize_left

    assert servant_ids == expected_ids
    assert master_len == 0
    assert right_size == 24
    assert left_size == 72


@pytest.mark.parametrize(
    "reader_cls",
    [ForwardReader, ReverseReader, VideoReader],
    ids=["forward_reader", "reverse_reader", "video_reader"],
)
def test_readers_start_raises_on_non_positive_limit(synthetic_cap, reader_cls):
    """Levanta ValueError ao chamar start com limit menor que 1."""
    with reader_cls(synthetic_cap, start=0, end=10, lazy=True) as reader:
        with pytest.raises(ValueError):
            reader.start(limit=0)
