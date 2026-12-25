import pytest

from aniseek import ReaderPool
from aniseek.core.frame_mapper import FrameMapper
from aniseek.core.reader_pool import FrameSync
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
    ("reader_cls", "kwargs", "expected_reverse"),
    [
        (ForwardReader, {}, False),
        (ReverseReader, {}, True),
        (VideoReader, {"direction": Direction.FORWARD}, False),
        (VideoReader, {"direction": Direction.REVERSE}, True),
    ],
    ids=["forward", "reverse", "video_forward", "video_reverse"],
)
def test_reader_is_reverse_contract(synthetic_cap, reader_cls, kwargs, expected_reverse):
    """Valida a propriedade is_reverse no contrato de todos os leitores."""
    with reader_cls(synthetic_cap, start=0, end=5, lazy=True, **kwargs) as reader:
        result = reader.is_reverse

    assert result == expected_reverse


def test_reader_contains_operator(synthetic_cap):
    """Verifica se o operador in identifica frames carregados no buffer do leitor."""
    with ForwardReader(synthetic_cap, start=0, end=10, buffersize=5, lazy=True) as reader:
        before_start = 0 in reader
        reader.read()
        in_buffer = 1 in reader
        out_of_range = 99 in reader

    assert before_start is False
    assert in_buffer is True
    assert out_of_range is False


def test_frame_sync_direction_swapping():
    """Valida empilhamento e inversao de sentido entre proceed e rewind no FrameSync."""
    mapper = FrameMapper([0, 1, 2, 3, 4], 10)
    sync = FrameSync(mapper)

    f1 = sync.get()
    f2 = sync.get()
    sync.rewind()
    f3 = sync.get()
    sync.proceed()
    f4 = sync.get()

    assert [f1, f2, f3, f4] == [0, 1, 1, 1]


def test_frame_sync_set_partitions_stacks():
    """Verifica se o metodo set reparte corretamente os frames entre as pilhas direita e esquerda."""
    mapper = FrameMapper([3, 8, 15, 29], 50)
    sync = FrameSync(mapper)

    sync.set(15)
    fwd_id = sync.get()
    sync.set(15)
    sync.rewind()
    rev_id = sync.get()

    assert fwd_id == 15
    assert rev_id == 8


def test_reader_pool_cache_hit_avoids_buffer_decoding(synthetic_cap):
    """Consome frames do cache de outro reader no pool sem iniciar decodificacao no segundo reader."""
    pool = ReaderPool(maxsize=50)
    r1 = pool.get_reader(ForwardReader, synthetic_cap, start=0, end=5)
    r2 = pool.get_reader(ForwardReader, synthetic_cap, start=0, end=5)

    frames_r1 = [r1.frame_id for _, _ in r1]
    frames_r2 = [r2.frame_id for _, _ in r2]
    r2_buffer_len = len(r2._reader.buffer)
    pool.close()

    assert frames_r1 == [0, 1, 2, 3, 4]
    assert frames_r2 == [0, 1, 2, 3, 4]
    assert r2_buffer_len == 0


def test_reader_pool_cache_miss_after_hit_syncs_seamlessly(synthetic_cap):
    """Sincroniza o reader real automaticamente quando ocorre cache miss apos leituras em cache."""
    pool = ReaderPool(maxsize=50)
    r1 = pool.get_reader(ForwardReader, synthetic_cap, start=0, end=5)
    r2 = pool.get_reader(ForwardReader, synthetic_cap, start=3, end=8)

    _ = list(r1)
    frames_r2 = [r2.frame_id for _, _ in r2]
    pool.close()

    assert frames_r2 == [3, 4, 5, 6, 7]


def test_reader_pool_proxy_set_frame_and_direction_swap(synthetic_cap):
    """Valida set_frame, rewind e proceed atraves do ReaderProxy no ReaderPool."""
    pool = ReaderPool(maxsize=50)
    proxy = pool.get_reader(VideoReader, synthetic_cap, start=0, end=20)

    proxy.set_frame(10)
    proxy.read()
    f1 = proxy.frame_id
    proxy.read()
    f2 = proxy.frame_id
    proxy.rewind()
    proxy.read()
    f3 = proxy.frame_id
    proxy.proceed()
    proxy.read()
    f4 = proxy.frame_id
    pool.close()

    assert [f1, f2, f3, f4] == [10, 11, 11, 11]


def test_reader_pool_maxsize_eviction(synthetic_cap):
    """Descarta os frames mais antigos do cache quando o limite maxsize for atingido."""
    pool = ReaderPool(maxsize=3)
    proxy = pool.get_reader(ForwardReader, synthetic_cap, start=0, end=5)

    _ = list(proxy)
    hit_0, _ = pool.read(0)
    hit_1, _ = pool.read(1)
    hit_2, _ = pool.read(2)
    hit_4, _ = pool.read(4)
    pool.close()

    assert hit_0 is False
    assert hit_1 is False
    assert hit_2 is True
    assert hit_4 is True


def test_reader_pool_clear_and_close(synthetic_cap):
    """Verifica se clear esvazia os caches e close encerra todos os leitores registrados."""
    pool = ReaderPool(maxsize=20)
    proxy = pool.get_reader(ForwardReader, synthetic_cap, start=0, end=5)

    proxy.read()
    hit_before_clear, _ = pool.read(0)
    pool.clear()
    hit_after_clear, _ = pool.read(0)
    pool.close()

    assert hit_before_clear is True
    assert hit_after_clear is False
    assert len(pool._cache) == 0


@pytest.mark.parametrize(
    ("radius", "expected_cached_ids"),
    [
        (0, [5]),
        (2, [3, 4, 5, 6, 7]),
        (5, [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]),
    ],
    ids=["radius_0_only_center", "radius_2_symmetric_window", "radius_5_clamped_bounds"],
)
def test_reader_pool_compact_keeps_window_only_in_proxy_cache_and_buffer(
    synthetic_cap, radius, expected_cached_ids
):
    """Mantem apenas frames no raio do cache do proxy, limpa seu buffer e preserva os demais leitores."""
    pool = ReaderPool(maxsize=50)
    r1 = pool.get_reader(VideoReader, synthetic_cap, start=0, end=10)
    r2 = pool.get_reader(ForwardReader, synthetic_cap, start=20, end=30)
    _ = list(r1)
    r1.set_frame(5)
    r1.read()
    r2.read()
    r2_cache_before = list(pool._cache[r2._reader].keys())

    pool.compact(r1, radius)
    r1_cached_ids = list(pool._cache[r1._reader].keys())
    r2_cached_ids = list(pool._cache[r2._reader].keys())
    r1_buf_right_len = len(r1._reader.buf_right)
    r1_buf_left_len = len(r1._reader.buf_left)
    r2_buf_len = len(r2._reader.buffer)
    pool.close()

    assert r1_cached_ids == expected_cached_ids
    assert r2_cached_ids == r2_cache_before
    assert r1_buf_right_len == 0
    assert r1_buf_left_len == 0
    assert r2_buf_len > 0


def test_reader_pool_compact_resumes_forward_and_reverse_seamlessly(synthetic_cap):
    """Retoma leitura direta e reversa com cache hit na janela e ressincronizacao no miss."""
    pool = ReaderPool(maxsize=50)
    r1 = pool.get_reader(VideoReader, synthetic_cap, start=0, end=15)
    _ = list(r1)
    r1.set_frame(5)
    r1.read()

    pool.compact(r1, radius=1)
    r1.read()
    hit_fwd_id = r1.frame_id
    buf_len_after_hit = len(r1._reader.buf_right)
    r1.read()
    miss_fwd_id = r1.frame_id

    r1.rewind()
    rev_ids = []
    for _ in range(5):
        r1.read()
        rev_ids.append(r1.frame_id)
    pool.close()

    assert hit_fwd_id == 6
    assert buf_len_after_hit == 0
    assert miss_fwd_id == 7
    assert rev_ids == [7, 6, 5, 4, 3]


def test_reader_pool_compact_with_step_uses_mapper_neighbors(synthetic_cap):
    """Preserva X vizinhos no FrameMapper quando o leitor utiliza step maior que 1."""
    pool = ReaderPool(maxsize=50)
    r1 = pool.get_reader(ForwardReader, synthetic_cap, start=0, end=30, step=5)
    _ = list(r1)
    r1.set_frame(10)
    r1.read()

    pool.compact(r1, radius=1)
    cached_ids = list(pool._cache[r1._reader].keys())
    pool.close()

    assert cached_ids == [5, 10, 15]


def test_reader_pool_compact_uses_set_frame_cursor_before_read(synthetic_cap):
    """Utiliza a posicao de set_frame como centro quando compact e chamado antes de read."""
    pool = ReaderPool(maxsize=50)
    r1 = pool.get_reader(VideoReader, synthetic_cap, start=0, end=10)
    _ = list(r1)
    r1.set_frame(4)

    pool.compact(r1, radius=1)
    cached_ids = list(pool._cache[r1._reader].keys())
    pool.close()

    assert cached_ids == [3, 4, 5]


def test_reader_pool_compact_raises_on_negative_radius(synthetic_cap):
    """Levanta ValueError ao informar raio negativo em compact."""
    pool = ReaderPool(maxsize=20)
    proxy = pool.get_reader(ForwardReader, synthetic_cap, start=0, end=5)

    with pytest.raises(ValueError):
        pool.compact(proxy, -1)
    pool.close()


def test_reader_pool_compact_raises_for_foreign_proxy(synthetic_cap):
    """Levanta ValueError quando o proxy informado nao pertence ao ReaderPool."""
    pool_a = ReaderPool(maxsize=20)
    pool_b = ReaderPool(maxsize=20)
    proxy_b = pool_b.get_reader(ForwardReader, synthetic_cap, start=0, end=5)

    with pytest.raises(ValueError):
        pool_a.compact(proxy_b, 2)
    pool_a.close()
    pool_b.close()


def test_reader_proxy_delegates_resize(synthetic_cap):
    """Repassa resize atraves do ReaderProxy para o leitor encapsulado."""
    pool = ReaderPool(maxsize=50)
    proxy = pool.get_reader(VideoReader, synthetic_cap, start=0, end=50, buffersize=30)

    proxy.resize(50)
    right_size = proxy._reader.buffersize_right
    left_size = proxy._reader.buffersize_left
    pool.close()

    assert right_size == 50
    assert left_size == 150


def test_reader_proxy_start_with_limit_after_set_frame(synthetic_cap):
    """Sincroniza o leitor e pre-carrega exatamente limit frames a partir de set_frame."""
    pool = ReaderPool(maxsize=50)
    proxy = pool.get_reader(VideoReader, synthetic_cap, start=0, end=50, buffersize=10)
    proxy.set_frame(20)

    proxy.start(limit=4)
    proxy._reader.servant._buffer.wait_task()
    proxy._reader.servant._buffer.unqueue()
    buffered_ids = [item[0] for item in proxy._reader.servant._buffer._primary]
    ret, _ = proxy.read()
    first_id = proxy.frame_id
    pool.close()

    assert buffered_ids == [20, 21, 22, 23]
    assert ret is True
    assert first_id == 20


def test_reader_proxy_start_with_limit_in_reverse(synthetic_cap):
    """Sincroniza o leitor em modo reverso e pre-carrega exatamente limit frames."""
    pool = ReaderPool(maxsize=50)
    proxy = pool.get_reader(
        VideoReader,
        synthetic_cap,
        start=0,
        end=50,
        direction=Direction.REVERSE,
        buffersize=10,
    )
    proxy.set_frame(20)

    proxy.start(limit=4)
    proxy._reader.servant._buffer.wait_task()
    proxy._reader.servant._buffer.unqueue()
    buffered_ids = [item[0] for item in proxy._reader.servant._buffer._primary]
    ret, _ = proxy.read()
    first_id = proxy.frame_id
    pool.close()

    assert buffered_ids == [19, 18, 17, 16]
    assert ret is True
    assert first_id == 19


def test_reader_proxy_start_raises_on_non_positive_limit(synthetic_cap):
    """Levanta ValueError ao informar limit menor que 1 em ReaderProxy.start."""
    pool = ReaderPool(maxsize=20)
    proxy = pool.get_reader(ForwardReader, synthetic_cap, start=0, end=10)

    with pytest.raises(ValueError):
        proxy.start(limit=0)
    pool.close()


class TruncatedVideoCapture(MyVideoCapture):
    """VideoCapture sintetico com frame_count nominal maior que o EOF decodificavel."""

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
def truncated_cap(tmp_path, monkeypatch):
    dummy_video = tmp_path / "truncated.mkv"
    dummy_video.touch()
    mock_cap = TruncatedVideoCapture(nominal_count=100, true_count=90)
    monkeypatch.setattr(
        "aniseek.core.sources.opencv.cv2.VideoCapture",
        lambda _: mock_cap,
    )
    return OpenCVVideoSource(dummy_video, buffersize=10)


def test_reader_pool_reverse_reader_syncs_after_start_eof_adjustment(truncated_cap):
    """Sincroniza FrameSync do ReverseReader apos ajuste de EOF durante start(limit)."""
    pool = ReaderPool(maxsize=100)
    rev = pool.get_reader(ReverseReader, truncated_cap, buffersize=10)
    rev.start(limit=15)
    rev._reader.buffer._buffer.wait_task()

    read_ids = []
    for _ in range(5):
        ret, frame = rev.read()
        read_ids.append((ret, frame is not None, rev.frame_id))
    pool.close()

    assert read_ids == [
        (True, True, 89),
        (True, True, 88),
        (True, True, 87),
        (True, True, 86),
        (True, True, 85),
    ]


def test_reader_pool_reverse_reader_syncs_on_cold_read_eof_adjustment(truncated_cap):
    """Sincroniza FrameSync do ReverseReader quando o ajuste de EOF ocorre durante read."""
    pool = ReaderPool(maxsize=100)
    rev = pool.get_reader(ReverseReader, truncated_cap, buffersize=10)

    read_ids = []
    for _ in range(5):
        ret, frame = rev.read()
        read_ids.append((ret, frame is not None, rev.frame_id))
    pool.close()

    assert read_ids == [
        (True, True, 89),
        (True, True, 88),
        (True, True, 87),
        (True, True, 86),
        (True, True, 85),
    ]


def test_reader_pool_forward_reader_completes_at_true_eof(truncated_cap):
    """Encerra is_task_complete do ForwardReader no EOF real sem frames fantasmas no FrameSync."""
    pool = ReaderPool(maxsize=100)
    fwd = pool.get_reader(ForwardReader, truncated_cap, start=85, end=100, buffersize=10)

    read_results = [(ret, fwd.frame_id) for ret, _ in fwd]
    completed = fwd.is_task_complete
    pool.close()

    assert read_results == [(True, 85), (True, 86), (True, 87), (True, 88), (True, 89)]
    assert completed is True


def test_reader_pool_video_reader_reverse_syncs_after_eof_adjustment(truncated_cap):
    """Sincroniza VideoReader em modo reverso no ReaderPool apos ajuste de EOF real."""
    pool = ReaderPool(maxsize=100)
    reader = pool.get_reader(
        VideoReader,
        truncated_cap,
        direction=Direction.REVERSE,
        buffersize=10,
    )
    reader.start(limit=10)
    reader._reader.servant._buffer.wait_task()

    ret1, frame1 = reader.read()
    id1 = reader.frame_id
    ret2, frame2 = reader.read()
    id2 = reader.frame_id
    pool.close()

    assert (ret1, frame1 is not None, id1) == (True, True, 89)
    assert (ret2, frame2 is not None, id2) == (True, True, 88)


def test_reader_pool_slice_beyond_true_eof_completes_cleanly(truncated_cap):
    """Finaliza is_task_complete sem erro quando o slice inteiro fica alem do EOF real."""
    pool = ReaderPool(maxsize=50)
    fwd = pool.get_reader(ForwardReader, truncated_cap, start=95, end=100, buffersize=10)

    ret, frame = fwd.read()
    completed = fwd.is_task_complete
    pool.close()

    assert ret is False
    assert frame is None
    assert completed is True
