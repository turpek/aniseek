# Documentação dos Leitores de Vídeo (`aniseek`)

O `aniseek` oferece uma arquitetura de leitura de frames de alta performance desacoplada de interfaces gráficas, utilizando buffers concorrentes em segundo plano (`threads`) e saltos rápidos sem sobrecarga de CPU via `cap.grab()` gerenciados pelo `FrameMapper`.

A biblioteca expõe três classes principais de leitores e um gerenciador de pool com cache compartilhado em seu pacote público (`aniseek`):

1. **`ForwardReader`**: Leitor unidirecional otimizado para avanço (`+1`).
2. **`ReverseReader`**: Leitor unidirecional otimizado para retrocesso (`-1`).
3. **`VideoReader`**: Leitor bidirecional cooperativo com duplo buffer e troca de marcha instantânea (`proceed` / `rewind`).
4. **`ReaderPool`**: Fábrica e gerenciador de múltiplos leitores (`ReaderProxy` + `FrameSync`) com cache de frames compartilhado em memória.

Todas as três classes herdam de **`BaseVideoReader`**, compartilhando a mesma interface uniforme de inicialização, amostragem, protocolo iterador e context manager (`with`).

---

## 1. Construtores e Parâmetros (`BaseVideoReader`)

O `aniseek` adota **tipagem estrita sem polimorfismo misto**:
- O construtor primário recebe **estritamente uma instância de `IFrameSource`**.
- O método de fábrica `@classmethod from_default` recebe **estritamente um caminho (`str` ou `Path`)**.

### A. Construtor Primário (Injeção de `IFrameSource`):

```python
BaseVideoReader(
    source: IFrameSource,
    *,
    start: int | float | str | None = None,
    end: int | float | str | None = None,
    step: int = 1,
    frames: list[int] | None = None,
    buffersize: int = 30,
    lazy: bool = False,
)
```

### B. Construtor Inteligente (`from_default`):

```python
BaseVideoReader.from_default(
    path: str | Path,
    *,
    start: int | float | str | None = None,
    end: int | float | str | None = None,
    step: int = 1,
    frames: list[int] | None = None,
    buffersize: int | None = None,
    fps: float | None = None,
    backend: type[IFrameSource] | str | None = None,
    lazy: bool = False,
)
```

### Tabela de Parâmetros:

| Parâmetro | Tipo | Padrão | Descrição |
| :--- | :--- | :--- | :--- |
| `source` | `IFrameSource` | *Obrigatório (`__init__`)* | Instância de backend de extração de frames (`OpenCVVideoSource`, `PyAVVideoSource`, `ImageSource` ou customizada). |
| `path` | `str \| Path` | *Obrigatório (`from_default`)* | Caminho para o arquivo de vídeo ou pasta de imagens. Resolvido automaticamente pelo `SourceRegistry`. |
| `start` | `int \| float \| str \| None` | `None` (0) | Ponto inicial: aceita índice de frame (`int`), segundos (`float`) ou timestamp (`str` ex: `"01:30"`). Omitir inicia no primeiro frame (`0`). |
| `end` | `int \| float \| str \| None` | `None` (total) | Ponto final limite: aceita índice de frame (`int`), segundos (`float`) ou timestamp (`str` ex: `"02:45"`). Omitir lê até o último frame. |
| `step` | `int` | `1` | Intervalo entre frames amostrados (pula intermediários via `cap.grab()`). |
| `frames` | `list[int] \| None` | `None` | Lista explícita e arbitrária de índices de frames a decodificar. Sobrepõe `start`/`end`/`step`. |
| `buffersize` | `int` | `30` | Capacidade máxima da fila em memória para pré-carregamento concorrente. |
| `fps` | `float \| None` | `None` | Sobrescrita opcional da taxa de quadros (`from_default`). |
| `backend` | `type[IFrameSource] \| str \| None` | `None` | Backend de decodificação (`"opencv"`, `"pyav"` ou subclasse de `IFrameSource`). Se `None`, usa o padrão do `SourceRegistry`. |
| `lazy` | `bool` | `False` | Quando `True`, adia o disparo da decodificação em segundo plano até a primeira chamada a `read()` ou chamada explícita a `start()`. |

> [!TIP]
> **Flexibilidade de Entrada com Determinismo no Core:**
> Se `start` ou `end` forem informados como tempo (`float` em segundos ou `str` como `"MM:SS"` ou `"HH:MM:SS.mmm"`), o construtor utiliza internamente [`resolve_frame_range`](file:///home/gui/python/aniseek/src/aniseek/time_utils.py) para convertê-los automaticamente no índice inteiro exato usando o `fps` da fonte.
> Todo o pipeline interno, buffers e leitores trabalham estritamente com **números inteiros** (`int`), preservando o determinismo absoluto.

---

### Propriedades e Métodos Disponíveis em Todos os Leitores:

- **`reader.read() -> tuple[bool, ndarray | None]`**: Lê o próximo frame na direção atual. Retorna `(True, frame)` em caso de sucesso ou `(False, None)` caso a tarefa tenha terminado ou haja falha de decodificação.
- **`reader.start(limit: int | None = None) -> None`**: Inicia explicitamente a coleta assíncrona de frames em segundo plano quando o leitor foi criado com `lazy=True`. Quando `limit` é informado (ex: `start(limit=5)`), pré-carrega temporariamente apenas `limit` frames na direção ativa (na própria thread do buffer, sem alterar `buffersize` nem os pisos de FPS).
- **`reader.clear() -> None`**: Esvazia imediatamente os frames armazenados nos buffers do leitor (ativo e passivo no `VideoReader`) sem encerrar as threads.
- **`reader.resize(buffersize: int) -> None`**: Redimensiona dinamicamente a capacidade dos buffers em tempo de execução respeitando os pisos adaptativos de FPS (no `VideoReader`, também aceita `buffersize_right` e `buffersize_left` independentes; delegado automaticamente pelo `ReaderProxy`).
- **`reader.set_frame(frame_id: int) -> None`**: Reposiciona o cursor de leitura diretamente para o índice de frame numérico indicado.
- **`reader.set_bounds(start: int, end: int) -> None`**: Redefine dinamicamente os limites de fatiamento (`start` e `end`) da leitura ativa.
- **`reader.is_task_complete -> bool`**: **A única verdade do ciclo de vida.** Retorna `True` estritamente quando todos os frames planejados pela amostragem/fatiamento foram consumidos.
- **`reader.is_reverse -> bool`**: Indica se o leitor opera atualmente em sentido reverso (`False` no `ForwardReader`, `True` no `ReverseReader`, dinâmico no `VideoReader`).
- **`reader.frame_id -> int | None`**: Retorna o índice real absoluto do último frame retornado por `read()`.
- **`reader.total_frames -> int`**: Total de frames brutos informados pela fonte.
- **`reader.fps -> float`**: Taxa de quadros por segundo da fonte.
- **`reader.size -> tuple[int, int]`**: Dimensões dos quadros de vídeo como `(width, height)` em pixels (obtido diretamente da fonte sem decodificação adicional).
- **`frame_id in reader -> bool`**: Operador de pertencimento (`__contains__`) que verifica se `frame_id` já se encontra pré-carregado no buffer ativo do leitor.
- **`len(reader) -> int`**: Quantidade total de frames que serão entregues na amostragem atual.
- **`for ret, frame in reader:`**: Suporte nativo a loop iterador. Itera continuamente até `is_task_complete`.
- **`with ... as reader:`**: Context manager que garante liberação automática de threads e descritores de vídeo via `.close()`.

---

> [!IMPORTANT]
> ### ⚠️ A Regra de Ouro: `is_task_complete` é a única verdade!
> No ecossistema OpenCV, containers de vídeo (como MP4/H.264/HEVC) frequentemente apresentam pequenas falhas de decodificação em frames intermediários ou perto do fim (retornando `ret == False`).
>
> **Nunca utilize `break` ao receber `ret == False`!**
> Se você aplicar um `break`, um único frame defeituoso descartará todos os frames subsequentes (causando falhas em rotinas de costura panorâmica/*stitch* ou interrupções precoces).
>
> **O padrão resiliente:** utilize sempre `is_task_complete` para governar o loop e utilize `continue` caso um frame individual falhe (`if not ret: continue`).

> [!NOTE]
> **Sincronização Automática com Fim Real de Vídeo (EOF):**
> Em arquivos onde a contagem de frames nominal do container difere da contagem decodificável real (ex: containers Matroska com cabeçalho truncado ou streams variáveis), o `BaseVideoReader` ajusta dinamicamente seu `FrameMapper` ao receber o evento de ajuste do backend. Isso garante que `is_task_complete` se torne `True` deterministicamente ao alcançar o último frame físico do arquivo, evitando requisições além do fim e deadlocks no encerramento.

---

## 2. `ForwardReader` (Leitura Direta)

O `ForwardReader` utiliza internamente um único buffer concorrente (`VideoBufferRight`) que avança linearmente do primeiro ao último frame especificado. É a escolha ideal quando a tarefa exige apenas processamento sequencial para frente.

### Características:
- **Consumo de Memória:** Baixo (apenas 1 fila de tamanho `buffersize`).
- **Sentido:** Estritamente crescente (`start -> end`).
- **Otimização:** Descarta frames pulados via `cap.grab()` sem decodificação de imagem na CPU/GPU.

### Exemplos de Uso:

```python
from aniseek import ForwardReader
from aniseek.core.sources import OpenCVVideoSource, ImageSource

# 1. Via from_default (lê o vídeo inteiro do início ao fim):
with ForwardReader.from_default("video.mp4") as reader:
    for ret, frame in reader:
        if not ret:
            continue
        process(frame)

# 2. Injeção direta de backend com fatiamento por Timestamp:
source = OpenCVVideoSource("video.mp4")
with ForwardReader(source, start="01:30", end="02:45.500") as reader:
    for ret, frame in reader:
        if not ret:
            continue
        process(frame)

# 3. Leitura de diretório de imagens com step:
img_source = ImageSource("caminho/imagens/", fps=30.0)
with ForwardReader(img_source, step=2) as reader:
    for ret, frame in reader:
        if not ret:
            continue
        process(frame)

# 4. Fatiamento por Índices de Frames (int) via loop while:
with ForwardReader.from_default("video.mp4", start=2160, end=3960) as reader:
    while not reader.is_task_complete:
        ret, frame = reader.read()
        if not ret:
            continue
        process_frame(reader.frame_id, frame)

# 5. Lista Explícita de Frames Arbitrários:
with ForwardReader.from_default("video.mp4", frames=[10, 25, 30, 150, 500]) as reader:
    for ret, frame in reader:
        if not ret:
            continue
        process_frame(reader.frame_id, frame)
```

---

## 3. `ReverseReader` (Leitura Reversa)

O `ReverseReader` opera com o `VideoBufferLeft`, projetado para decodificar e entregar frames em ordem decrescente. Ele divide a leitura em blocos no sentido inverso e alimenta uma fila de saída em ordem decrescente de forma assíncrona.

### Características:
- **Consumo de Memória:** Baixo (apenas 1 fila de buffer reverso).
- **Sentido:** Estritamente decrescente (`end - 1 -> start`).
- **Casos de Uso:** Análise retrospectiva de eventos, rotulagem do final para o início, buscas reversas.

### Exemplos de Uso:

```python
from aniseek import ReverseReader

# 1. Ler todo o vídeo em ordem decrescente (do último frame até o frame 0):
with ReverseReader.from_default("video.mp4") as reader:
    for ret, frame in reader:
        if not ret:
            continue
        print(f"Frame reverso: {reader.frame_id}")

# 2. Ler trecho específico por tempo ("01:00" até "00:00"):
with ReverseReader.from_default("video.mp4", start=0, end="01:00") as reader:
    for ret, frame in reader:
        if not ret:
            continue
        print(f"Frame reverso: {reader.frame_id}")

# 3. Ler últimos 60 frames por índices inteiros:
with ReverseReader.from_default("video.mp4", start=940, end=1000) as reader:
    while not reader.is_task_complete:
        ret, frame = reader.read()
        if not ret:
            continue
        print(f"Frame lido em ordem reversa: {reader.frame_id}")
```

---

## 4. `VideoReader` (Leitura Bidirecional Cooperativa)

O `VideoReader` mantém dois buffers concorrentes simultâneos (`VideoBufferRight` e `VideoBufferLeft`) operando sob o padrão **Servant / Master**.

### Assinatura dos Construtores:

```python
# Construtor Primário (Injeção de IFrameSource)
VideoReader(
    source: IFrameSource,
    *,
    start: int | float | str | None = None,
    end: int | float | str | None = None,
    step: int = 1,
    frames: list[int] | None = None,
    direction: Direction | str = Direction.FORWARD,
    buffersize: int = 30,
    lazy: bool = False,
)

# Construtor Alternativo Inteligente
VideoReader.from_default(
    path: str | Path,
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
)
```

### Métodos e Propriedades Exclusivos do `VideoReader`:

- **`reader.direction -> Direction`**: Retorna o sentido de reprodução ativo no momento (`Direction.FORWARD` ou `Direction.REVERSE`).
- **`reader.proceed()`**: Altera o sentido ativo para avanço (`+1`).
- **`reader.rewind()`**: Altera o sentido ativo para retrocesso (`-1`).
- **`reader.is_forward -> bool`**: Retorna `True` se o sentido atual for avanço.
- **`reader.is_reverse -> bool`**: Retorna `True` se o sentido atual for retrocesso.
- **Parâmetro `direction`**: Permite iniciar diretamente em `Direction.FORWARD` (padrão) ou `Direction.REVERSE` (strings `"forward"` e `"reverse"` também são aceitas).
- **Parâmetro `backend`**: Permite selecionar o backend de decodificação (`"opencv"`, `"pyav"` ou classe customizada).

### Dimensionamento Adaptativo de Buffer e Throughput Reverso:
O `VideoReader` implementa dimensionamento adaptativo automático baseado no FPS da fonte de vídeo:
- **Prevenção de Starvation:** Ajusta a profundidade dos buffers de acordo com a taxa nativa de quadros, garantindo que o `VideoBufferLeft` sempre mantenha blocos de frames decodificados suficientes para suprir o consumidor sem bloqueios.
- **Throughput Extremo de 500+ FPS:** Permite navegação e inspeção reversa contínua ultra-rápida (514+ FPS em 720p), eliminando o clássico gargalo de lentidão de decodificação reversa do OpenCV.

### Exemplos de Uso:

#### A. Leitura Bidirecional com Troca de Sentido em Tempo Real:

```python
from aniseek import Direction, VideoReader

# Inicia fatiado por tempo em avanço (ou Direction.REVERSE)
with VideoReader.from_default("video.mp4", start="00:30", end="02:00", direction=Direction.FORWARD) as reader:
    print(f"Direção inicial: {reader.direction}")  # Direction.FORWARD

    # Avança alguns frames
    for _ in range(50):
        ret, frame = reader.read()
        if not ret:
            continue
        print(f"Avançando: frame {reader.frame_id}")

    # Alterna instantaneamente para trás com latência zero
    print("Trocando sentido para REWIND...")
    reader.rewind()
    print(f"Nova direção: {reader.direction}")  # Direction.REVERSE

    # Lê 20 frames para trás (reaproveita cache da memória)
    for _ in range(20):
        ret, frame = reader.read()
        if not ret:
            continue
        print(f"Retrocedendo: frame {reader.frame_id}")

    # Retoma avanço
    print("Retomando PROCEED...")
    reader.proceed()
    ret, frame = reader.read()
    print(f"Novo frame em avanço: {reader.frame_id}")
```

#### B. Utilizando o Backend PyAV para Codecs Modernos (AV1 10-bit / HEVC):

```python
from aniseek import VideoReader

# Decodificação de alta performance com PyAV/libdav1d:
with VideoReader.from_default("anime_10bit.mkv", backend="pyav") as reader:
    for ret, frame in reader:
        if not ret:
            continue
        process_frame(reader.frame_id, frame)
```

---

## 5. Pool de Leitores com Cache Compartilhado (`ReaderPool`, `ReaderProxy` e `FrameSync`)

Definido em [`aniseek.core.reader_pool`](file:///home/gui/python/aniseek/src/aniseek/core/reader_pool.py) (com `ReaderPool` reexportado na raiz `aniseek`), o sistema de pool permite instanciar múltiplos leitores sobre o mesmo vídeo compartilhando os frames já decodificados em memória.

### Arquitetura e Funcionamento:

1. **`ReaderPool(maxsize: int = 100)`**:
   - Mantém um dicionário `OrderedDict[int, ndarray]` por leitor registrado, com política de descarte FIFO limitada a `maxsize` frames por leitor (valores `<= 0` desativam o limite).
   - `get_reader(cls=VideoReader, *args, **kwargs) -> ReaderProxy`: instancia o leitor passando `lazy=True` por padrão (evitando que leitores secundários disparem decodificação em background antes de um *cache miss*), registra o leitor no pool e devolve um `ReaderProxy`.
   - `read(frame_id) -> tuple[bool, ndarray | None]`: verifica todos os caches do pool; em caso de acerto (*hit*), retorna `(True, frame)` diretamente da RAM.
   - `put(reader, frame_id, frame) -> None`: armazena o frame recém-decodificado no cache do respectivo leitor.
   - `compact(proxy, radius) -> None`: modo ocioso para economia de RAM e CPU — consolida e preserva apenas os frames em cache dentro do raio `±radius` (pelo `FrameMapper`) ao redor da posição atual de `proxy`, descartando os demais frames e chamando `reader.clear()` em todos os leitores do pool.
   - `clear() -> None`: esvazia todos os caches `OrderedDict` e limpa os buffers internos (`reader.clear()`) de todos os leitores registrados.
   - `close() -> None`: limpa todos os caches e encerra todos os leitores do pool (`reader.close()`).

2. **`ReaderProxy(reader, pool)`**:
   - Envolve o leitor concreto (`ForwardReader`, `ReverseReader` ou `VideoReader`) oferecendo a mesma interface pública (`read()`, `set_frame()`, `set_bounds()`, `proceed()`, `rewind()`, `clear()`, `close()`, `len()`, `in`, iteração e context manager), delegando demais atributos via `__getattr__`.
   - **Fluxo do `read()`:**
     1. Obtém o próximo `target_id` através do `FrameSync`.
     2. Consulta `pool.read(target_id)`. Se houver **cache hit**, devolve o frame instantaneamente sem acionar o leitor físico nem iniciar seu buffer.
     3. Se houver **cache miss**, verifica se `target_id in self._reader`; caso contrário, reposiciona o leitor físico com `self._reader.set_frame(self._sync.seek_id)`.
     4. Lê do leitor real até alcançar `target_id`, populando `pool.put(...)` a cada frame lido para beneficiar os demais leitores.

3. **`FrameSync(mapping, reverse=False)`**:
   - Sincronizador de cursor em pilha dupla (`_right` e `_left` sobre `deque[int]`) construído a partir do `FrameMapper`.
   - Garante que `frame_id`, `is_complete`, `proceed()`, `rewind()` e `set(frame_id)` (particionamento via `bisect.bisect_left`) permaneçam totalmente consistentes mesmo quando leituras consecutivas alternam entre *cache hit* e *cache miss*.

### Exemplo de Uso:

```python
from aniseek import ForwardReader, ReaderPool, VideoReader
from aniseek.core.sources import OpenCVVideoSource

src_a = OpenCVVideoSource("video.mp4")
src_b = OpenCVVideoSource("video.mp4")

pool = ReaderPool(maxsize=100)
try:
    # Ambos criados com lazy=True automaticamente
    reader_a = pool.get_reader(ForwardReader, src_a, start=0, end=20)
    reader_b = pool.get_reader(VideoReader, src_b, start=10, end=30)

    # reader_a decodifica 0..19 e armazena no cache compartilhado
    for ret, frame in reader_a:
        if ret:
            pass

    # reader_b lê 10..19 direto do cache sem decodificar e sincroniza o leitor físico no frame 20
    for ret, frame in reader_b:
        if ret:
            pass

    # Pré-aquecer apenas os 5 primeiros frames em background sem alterar buffersize:
    reader_b.start(limit=5)

    # Modo ocioso: mantém apenas ±5 frames em volta de reader_b na cache e limpa todos os buffers:
    pool.compact(reader_b, radius=5)

    # Limpar caches e buffers entre tarefas mantendo os leitores abertos:
    pool.clear()
finally:
    pool.close()
```

---

## 6. Utilitários de Tempo (`aniseek.time_utils`)

Para cálculos manuais de conversão fora dos leitores, o submódulo `time_utils` disponibiliza funções puras:

```python
from aniseek.time_utils import (
    resolve_frame_range,
    time_to_frame,
    frame_to_seconds,
    frame_to_timestamp,
    seconds_to_timestamp,
    timestamp_to_seconds,
)

# 1. Normalizar limites (retorna índices inteiros com clamping):
start_fid, end_fid = resolve_frame_range(total_frames=1000, start="01:30", end="02:45", fps=24.0)

# 2. Timestamp para frame:
fid = time_to_frame("01:15.500", fps=24.0)  # -> 1812

# 3. Frame para segundos e timestamp:
secs = frame_to_seconds(1812, fps=24.0)      # -> 75.5
stamp = frame_to_timestamp(1812, fps=24.0)   # -> "00:01:15.500"
```

---

## 7. Tabela Comparativa de Escolha

| Recurso | `ForwardReader` | `ReverseReader` | `VideoReader` | `ReaderProxy` (`ReaderPool`) |
| :--- | :---: | :---: | :---: | :---: |
| **Sentido Suportado** | Apenas Avanço (`+1`) | Apenas Retrocesso (`-1`) | Bidirecional (`+1` e `-1`) | Herda do leitor encapsulado |
| **Alternância Dinâmica** | ❌ Não | ❌ Não | ✅ Sim (`proceed()` / `rewind()`) | ✅ Sim (se `VideoReader`) |
| **Buffers Concorrentes** | 1 (`Right`) | 1 (`Left`) | 2 (`Right` + `Left`) | Sob demanda (`lazy=True`) |
| **Cache Compartilhado** | ❌ Isolado | ❌ Isolado | ❌ Isolado (apenas interno) | ✅ Sim (entre leitores do pool) |
| **Modo `lazy` / `start()` / `clear()`** | ✅ Sim | ✅ Sim | ✅ Sim | ✅ Sim |
| **Operador `frame_id in reader`** | ✅ Sim | ✅ Sim | ✅ Sim | ✅ Sim |
| **Fatiamento (`start`/`end`/`step`)** | ✅ Sim (int, float, str) | ✅ Sim (int, float, str) | ✅ Sim (int, float, str) | ✅ Sim (via `get_reader`) |
| **Vídeo Completo (omitir start/end)**| ✅ Sim | ✅ Sim | ✅ Sim | ✅ Sim |
| **Lista de Frames Arbitrária** | ✅ Sim | ✅ Sim | ✅ Sim | ✅ Sim |
| **Indicação `is_task_complete`** | ✅ Sim (Soberano) | ✅ Sim (Soberano) | ✅ Sim (Soberano) | ✅ Sim (via `FrameSync`) |
| **Context Manager (`with`)** | ✅ Sim | ✅ Sim | ✅ Sim | ✅ Sim |
| **Caso Recomendado** | Pipelines lineares e inferência de IA | Inspeções retrospectivas pontuais | Navegação interativa em UI / Players | Múltiplos leitores/janelas sobre o mesmo vídeo |
