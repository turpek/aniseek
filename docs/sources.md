# Fontes de Frames e Backends (`aniseek.core.sources`)

O `aniseek` adota uma arquitetura de decodificação totalmente desacoplada. O motor de leitura (`reader_task`, buffers concorrentes, `VideoReader`) consome estritamente o contrato da interface abstrata **`IFrameSource`**, sem depender diretamente de `cv2.VideoCapture` ou de qualquer biblioteca específica.

---

## 1. Contrato da Interface (`IFrameSource`)

Definido em `aniseek.core.interfaces.source`, todo backend deve implementar os seguintes métodos e propriedades:

```python
from abc import ABC, abstractmethod
from numpy import ndarray

class IFrameSource(ABC):
    """Generic interface for frame extraction sources."""

    @property
    @abstractmethod
    def frame_count(self) -> int:
        """Total de quadros disponíveis na fonte."""
        ...

    @property
    @abstractmethod
    def fps(self) -> float:
        """Taxa de quadros por segundo da fonte."""
        ...

    @property
    def size(self) -> tuple[int, int]:
        """Dimensões dos quadros de vídeo como (largura, altura) em pixels."""
        ...

    @abstractmethod
    def seek(self, frame_id: int) -> None:
        """Posiciona o cursor de leitura no frame especificado (0-based)."""
        ...

    @abstractmethod
    def read(self) -> tuple[bool, ndarray | None]:
        """Decodifica e retorna o próximo frame. Retorna (success, frame)."""
        ...

    @abstractmethod
    def grab(self) -> bool:
        """Avança o cursor sem decodificar o frame (pulo leve de cabeçalho)."""
        ...

    @abstractmethod
    def is_opened(self) -> bool:
        """Verifica se a fonte está aberta e pronta para leitura."""
        ...

    @abstractmethod
    def release(self) -> None:
        """Libera todos os descritores e recursos mantidos pela fonte."""
        ...
```

---

## 2. Backends Nativos

### A. `OpenCVVideoSource` (`aniseek.core.sources.opencv`)

Backend padrão para arquivos de vídeo individuais (`.mp4`, `.mkv`, `.avi`, `.mov`, `.webm`, etc.).

```python
from aniseek.core.sources import OpenCVVideoSource

source = OpenCVVideoSource("meu_video.mp4")
print(f"Total de frames: {source.frame_count}")
print(f"FPS: {source.fps}")
print(f"Dimensões: {source.size}")  # (width, height)

# Suporte nativo a context manager:
with OpenCVVideoSource("meu_video.mp4") as src:
    success, frame = src.read()
```

#### Características e Otimizações de Performance:
- **TTFF Instantâneo (Resolução *Lazy*):** Elimina validações síncronas pesadas durante a inicialização (`__init__`), permitindo abertura de vídeos grandes em milissegundos.
- **Indexação Binária de Keyframes (MKV Cues):** Extração direta e sem dependências externas dos pontos de chave (`Cues`) do container Matroska via parser EBML nativo (`extract_mkv_cues`).
- **Reverse Tail Probe & Sincronização de Cauda:** Localiza deterministicamente o último frame decodificável usando candidatos a quadros-chave ou busca binária em containers com metadados truncados, restrito à proximidade do fim nominal.
- **Recuperação Progressiva $2^N$ e Pulo de Buracos de Stream:** Diante de falhas locais de decodificação no meio do vídeo, o leitor realiza tentativas exponenciais locais $2^N$ ($N \in \{0, 1, 2, 3, 4\} \implies 1, 2, 4, 8, 16$ quadros à frente). Para buracos maiores, utiliza busca galopante exponencial em quadros-chave ou busca binária sem corromper o `frame_count` nominal do vídeo.
- **Hook `on_frame_count_changed`:** Notifica automaticamente os leitores e o gestor de seções (`SectionManager`) caso o total real de quadros seja ajustado durante a decodificação.
- **`seek` Otimizado:** Só emite instrução de posicionamento para o container nativo caso o frame desejado seja diferente da posição atual do cursor.
- **Suporte a `grab`:** Utiliza `cap.grab()` para avanços rápidos sem carga pesada de decodificação de pixels na CPU/GPU.

---

### B. `PyAVVideoSource` (`aniseek.core.sources.pyav`)

Backend moderno de alta performance baseado em **PyAV** e **FFmpeg** / **libdav1d**, projetado para superar as limitações do OpenCV com codecs avançados e perfis de cor modernos.

```python
from aniseek.core.sources import PyAVFormat, PyAVVideoSource

source = PyAVVideoSource("anime_10bit.mkv")
print(f"Total de frames: {source.frame_count}")
print(f"FPS: {source.fps}")
print(f"Dimensões: {source.size}")  # (width, height)

# Exemplo de geração rápida de miniaturas (thumbnails) com downscaling nativo e loop filter desligado:
with PyAVVideoSource(
    "anime_10bit.mkv",
    target_size=(320, 180),           # Redimensiona via libswscale diretamente em C
    interpolation="FAST_BILINEAR",    # Algoritmo de interpolação rápido
    format=PyAVFormat.BGR,            # Formato de cor
    skip_loop_filter="ALL",           # Desativa deblocking filter (+30% FPS na decodificação)
    readonly=True,                    # Evita cópias de memória adicionais
) as src:
    success, thumb = src.read()
    # thumb.shape == (180, 320, 3)
```

#### Parâmetros do Construtor:
| Parâmetro | Tipo | Padrão | Descrição |
| :--- | :--- | :--- | :--- |
| `path` | `str \| Path` | *Obrigatório* | Caminho para o arquivo de vídeo. |
| `target_size` | `tuple[int, int] \| None` | `None` | Dimensões alvo `(width, height)`. Quando definido, o PyAV executa downscaling vetorizado via `libswscale` em C durante a decodificação, reduzindo o consumo de RAM em até 90% e acelerando a extração em até 5x. |
| `interpolation` | `str` | `"FAST_BILINEAR"` | Algoritmo de interpolação para o redimensionamento (`"FAST_BILINEAR"`, `"BILINEAR"`, `"BICUBIC"`, `"AREA"`, etc.). |
| `format` | `PyAVFormat \| str` | `PyAVFormat.BGR` | Espaço de cor (`BGR`, `RGB`, `GRAY`, `BGRA`, `RGBA` ou strings como `"bgr24"`). |
| `dtype` | `np.dtype \| type` | `np.uint8` | Tipo de dados NumPy (`np.uint8`, `np.uint16` para 10/12-bit HDR, `np.float32`). |
| `readonly` | `bool` | `False` | Se `True`, marca o array retornado com `flags.writeable = False` para segurança e otimização de memória. |
| `buffersize` | `int` | `30` | Capacidade do buffer interno de decodificação. |
| `fps` | `float \| None` | `None` | Sobrescrita manual da taxa de quadros (ou detectado automaticamente). |
| `thread_type` | `str` | `"AUTO"` | Estratégia de multithreading do codec FFmpeg (`"AUTO"`, `"FRAME"`, `"SLICE"`). |
| `thread_count` | `int` | `0` | Quantidade de threads do codec (0 = detecção automática pelo FFmpeg). |
| `skip_loop_filter` | `str \| None` | `None` | Desativa o filtro de deblocking na CPU (`"ALL"`, `"NONREF"`, `"BIDIR"`, `"NONKEY"`). Usar `"ALL"` acelera a decodificação em 25% a 35% com artefatos imperceptíveis em thumbnails. |
| `skip_frame` | `str \| None` | `None` | Pula a decodificação de tipos de quadros (`"NONREF"` para descartar B-frames, `"NONKEY"` para manter apenas keyframes). Ideal para amostragem esparsa e fast-forward. |
| `cache_size` | `int \| None` | `None` | Capacidade máxima de `av.VideoFrame`s nativos retidos no `PyAVBuffer` interno (mínimo `1`). Quando `None`, usa `max(60, buffersize * 2)`. Valores pequenos (ex.: `2`) reduzem drasticamente o uso de RAM em leitura sequencial ou geração de thumbnails. |

#### Características e Diferenciais:
- **Suporte Nativo a Codecs Modernos e 10-bit:** Decodifica com precisão **AV1 10-bit** (`yuv420p10le` via `libdav1d`), **HEVC/H.265** e perfis avançados de H.264 (Hi10P) onde o OpenCV frequentemente falha ou gera frames corrompidos.
- **Redimensionamento Nativo em C (`target_size`):** Elimina a necessidade de chamadas subsequentes a `cv2.resize()` no código cliente, reduzindo dramaticamente a alocação de heap.
- **Otimizações de Throughput (`skip_loop_filter` & `skip_frame`):** Permite desativar o filtro de deblocking para ganho de até 35% de FPS ou descartar quadros não-referenciais para processamento acelerado.
- **Buffer FIFO Configurável (`PyAVBuffer`):** Mantém um cache interno deslizante FIFO (`OrderedDict`) de `av.VideoFrame`s decodificados na resolução nativa; seu tamanho máximo pode ser controlado via `cache_size` (evitando retenção desnecessária de frames inteiros em RAM quando o consumidor opera em modo sequencial ou com `target_size`).
- **Busca Binária Precisa para Fim de Vídeo (EOF):** Realiza verificação rápida pelo fim real da stream (`validate_frame_count` / `_find_true_frame_count`) através de busca binária em keyframes e sondagem de cauda, eliminando leituras inválidas causadas por metadados truncados do container.
- **Implementação Estrita de `IFrameSource`:** Totalmente compatível como backend *drop-in* para `VideoReader`, `ForwardReader`, `ReverseReader` e `FrameViewer`. Zero métodos ou propriedades redundantes expostos na interface.

---

### C. `ImageSource` (`aniseek.core.sources.image`)

Backend nativo para leitura sequencial de diretórios contendo imagens numeradas ou nomeadas.

```python
from aniseek.core.sources import ImageSource

# Lê todas as imagens compatíveis no diretório em ordem alfabética natural
source = ImageSource("caminho/para/pasta_frames/", fps=30.0)

print(f"Total de imagens encontradas: {source.frame_count}")
print(f"FPS configurado: {source.fps}")
print(f"Dimensões: {source.size}")  # (width, height)
```

#### Características:
- **Extensões Suportadas:** `.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`.
- **`seek` Instantâneo:** O reposicionamento do cursor é imediato (ajuste de índice em lista de caminhos em memória).
- **`grab` com Custo Zero:** O `grab()` apenas incrementa o cursor numérico, sem ler o arquivo do disco.

---

## 3. Metadados Reutilizáveis (`MediaInfo`)

Definido em [`aniseek.core.media_info`](file:///home/gui/python/aniseek/src/aniseek/core/media_info.py) (e reexportado na raiz `aniseek`), o **`MediaInfo`** é um contêiner *thread-safe* leve que armazena o `path` do arquivo de mídia e os metadados já descobertos (`nominal_frame_count`, `true_frame_count`, `fps`, `size` nativo e `keyframes`), evitando repetir sondagens de EOF (`_find_true_frame_count`) e parsing de MKV Cues ao fechar e reabrir o mesmo vídeo.

```python
from aniseek import MediaInfo, VideoReader
from aniseek.core.sources import PyAVVideoSource

# Objeto leve (0 file descriptors, 0 threads):
media = MediaInfo("Romelia Senki 11.mkv")

# 1ª abertura: descobre e grava size nativo, fps, keyframes e true_frame_count no próprio `media`
with PyAVVideoSource(media, target_size=(240, 135)) as src:
    src.validate_frame_count()

# 2ª abertura (ou via SourceRegistry / from_default): reutiliza tudo sem nova sondagem!
with VideoReader.from_default(media, backend="pyav") as reader:
    print(media.frame_count, media.size)  # size permanece a dimensão nativa do vídeo

# Serialização opcional entre sessões:
payload = media.to_dict()
restored = MediaInfo.from_dict(payload)
```

#### Características:
- **Invalidação Automática:** Armazena fingerprint `(file_size, mtime_ns)`; ao reabrir em `OpenCVVideoSource` ou `PyAVVideoSource`, `sync_file_state()` limpa os metadados automaticamente caso o arquivo tenha sido modificado ou substituído no disco.
- **Thread-Safe:** Todas as atualizações e leituras de `keyframes`/`frame_count` são protegidas por `threading.Lock`, permitindo compartilhar o mesmo `MediaInfo` entre leitores paralelos (ex.: `ForwardReader` + `ReverseReader`).
- **Compatível com `str | Path`:** Passar string ou `Path` continua funcionando normalmente em todas as fontes e fábricas.

---

## 4. Gerenciamento Global e Alternância (`SourceRegistry`)

O **`SourceRegistry`** (`aniseek.core.sources.registry`) é o singleton responsável por registrar as classes padrão de vídeo e imagem e resolver caminhos automaticamente.

### Backends Disponíveis no Registro:

O dicionário `AVAILABLE_VIDEO_BACKENDS` expõe os backends suportados para seleção direta por string:
- `"opencv"`: `OpenCVVideoSource` (padrão)
- `"pyav"`: `PyAVVideoSource`

### A. Resolução Inteligente (`create_source`)

O método `source_registry.create_source(path, buffersize=None, backend=None)` inspeciona o caminho fornecido e o parâmetro `backend`:
- Se for **diretório** (`p.is_dir()`): instancia `ImageSource`.
- Se tiver **extensão de vídeo** (`.mp4`, `.mkv`, `.avi`, etc.): instancia o backend selecionado (`OpenCVVideoSource` por padrão, ou `PyAVVideoSource` se especificado).
- Se tiver extensão não suportada (ex: `.pdf`, `.txt`): levanta `ValueError`.

```python
from aniseek.core.sources import source_registry

# Retorna uma instância de OpenCVVideoSource (padrão):
video_src = source_registry.create_source("video.mp4")

# Retorna uma instância de PyAVVideoSource via parâmetro backend:
pyav_src = source_registry.create_source("anime.mkv", backend="pyav")

# Retorna uma instância de ImageSource para diretórios:
img_src = source_registry.create_source("pasta_frames/")
```

---

### B. Alternância Temporária via Context Manager (`use()`)

Para alternar backends temporariamente sem afetar o restante da aplicação (aceita tanto classes quanto strings como `"pyav"` ou `"opencv"`):

```python
from aniseek.core.sources import source_registry
from aniseek import VideoReader

# Alterna para PyAV passando string ou classe:
with source_registry.use(video="pyav"):
    # Dentro deste bloco, qualquer chamada from_default() usará PyAVVideoSource
    reader = VideoReader.from_default("video.mp4")

# Fora do bloco, o registry volta automaticamente para OpenCVVideoSource
```

---

### C. Registro Permanente de Novo Backend

Para substituir o backend padrão globalmente:

```python
from aniseek.core.sources import source_registry
from minha_lib import PyAVVideoSource

# Define PyAVVideoSource como o novo backend padrão de vídeo:
source_registry.video_source = PyAVVideoSource

# Redefinir para os padrões de fábrica:
source_registry.reset()
```

---

## 4. Criando um Backend Personalizado

Para criar seu próprio backend (ex: decodificador baseado em PyAV, Decord, GPU/NVDEC ou gerador sintético em memória), basta herdar de `IFrameSource`:

```python
import numpy as np
from aniseek.core.interfaces.source import IFrameSource

class SyntheticSource(IFrameSource):
    """Fonte sintética que gera frames geométricos em memória sem arquivos."""

    def __init__(self, count: int = 500, fps: float = 30.0):
        self._frame_count = count
        self._fps = fps
        self._cursor = 0
        self._opened = True

    @property
    def frame_count(self) -> int:
        return self._frame_count

    @property
    def fps(self) -> float:
        return self._fps

    def seek(self, frame_id: int) -> None:
        self._cursor = max(0, min(frame_id, self._frame_count))

    def read(self) -> tuple[bool, np.ndarray | None]:
        if not self._opened or self._cursor >= self._frame_count:
            return False, None
        # Gera uma imagem sintética
        frame = np.full((480, 640, 3), (self._cursor % 256), dtype=np.uint8)
        self._cursor += 1
        return True, frame

    def grab(self) -> bool:
        if not self._opened or self._cursor >= self._frame_count:
            return False
        self._cursor += 1
        return True

    def is_opened(self) -> bool:
        return self._opened

    def release(self) -> None:
        self._opened = False
```

### Integrando ao `VideoReader` ou `FrameViewer`:

Basta passar a instância diretamente ao construtor primário:

```python
from aniseek import VideoReader
from aniseek.view import FrameViewer

synthetic = SyntheticSource(count=1000)

# 1. Usar com o VideoReader bidirecional:
with VideoReader(synthetic) as reader:
    frame_id, frame = reader.proceed()

# 2. Usar com o FrameViewer interativo:
with FrameViewer(synthetic) as viewer:
    while not viewer.quit():
        ret, frame = viewer.read()
        viewer.show(ret, frame)
```
