"""Reconhecimento de fala do Jarvis: faster-whisper, modelo carregado UMA vez.

Ordem de preferência (a primeira que carregar e passar num teste curto vale):
  1. GPU NVIDIA: large-v3-turbo em float16;
  2. GPU: large-v3-turbo em int8_float16 (se faltar VRAM);
  3. CPU: small em int8 (o large-v3-turbo em CPU leva ~15 s por comando: inviável).
Com Helldivers 2 / Rainbow Six abertos o modelo sai da GPU (para não disputar VRAM com o jogo) e
a transcrição passa para a CPU; quando o jogo fecha, volta para a GPU.

A palavra de ativação ("Hey Jarvis", openWakeWord) NÃO passa por aqui.
Ajustes por variável de ambiente: JARVIS_STT_DEVICE=auto|cuda|cpu, JARVIS_STT_MODELO, JARVIS_CUDA_DLLS.
"""

from __future__ import annotations

import gc
import io
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

import numpy as np

TAXA_STT = 16000


# ------------------------------------------------------------------ áudio
def para_float32_16k_mono(wav: bytes) -> np.ndarray:
    """WAV (qualquer taxa, mono ou estéreo) -> float32 mono 16 kHz, o que o Whisper espera."""
    import soundfile as sf

    dados, taxa = sf.read(io.BytesIO(wav), dtype="float32", always_2d=True)
    mono = dados.mean(axis=1) if dados.shape[1] > 1 else dados[:, 0]
    if taxa != TAXA_STT and len(mono):
        n = max(1, int(round(len(mono) * TAXA_STT / taxa)))
        mono = np.interp(np.linspace(0, len(mono) - 1, n), np.arange(len(mono)), mono).astype("float32")
    return np.ascontiguousarray(mono, dtype="float32")


# ------------------------------------------------------------------ CUDA
def preparar_cuda() -> str | None:
    """Acha a cuBLAS 12 (cublas64_12.dll) e põe a pasta no caminho de DLLs. Devolve a pasta ou None.
    Procura em: JARVIS_CUDA_DLLS, runtime do Ollama (que o Jarvis já exige), pacotes nvidia-* do pip, CUDA_PATH."""
    pastas: list[Path] = []
    extra = os.environ.get("JARVIS_CUDA_DLLS")
    if extra:
        pastas.append(Path(extra))
    ollama = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "lib" / "ollama"
    if ollama.is_dir():
        pastas += sorted(ollama.glob("cuda_v12*"), reverse=True)
    for p in sys.path:
        pastas += [Path(p) / "nvidia" / "cublas" / "bin", Path(p) / "nvidia" / "cudnn" / "bin"]
    cuda_path = os.environ.get("CUDA_PATH")
    if cuda_path:
        pastas.append(Path(cuda_path) / "bin")
    for pasta in pastas:
        if (pasta / "cublas64_12.dll").exists():
            try:
                os.add_dll_directory(str(pasta))  # type: ignore[attr-defined]
            except (OSError, AttributeError):
                pass
            os.environ["PATH"] = str(pasta) + os.pathsep + os.environ.get("PATH", "")
            return str(pasta)
    return None


def cuda_disponivel() -> bool:
    try:
        import ctranslate2  # type: ignore[import-not-found]

        return ctranslate2.get_cuda_device_count() > 0 and preparar_cuda() is not None
    except Exception:
        return False


# --------------------------------------------------------------- transcritor
def _fabrica_padrao(nome: str, device: str, compute: str):
    from faster_whisper import WhisperModel  # type: ignore[import-not-found]

    # 1º só com os arquivos que já estão no disco: sem consultar o Hugging Face, que sem internet (ou com a conexão
    # morta, como numa troca de rede) deixava o Jarvis "carregando" para sempre. Só baixa se ainda não existir.
    try:
        return WhisperModel(nome, device=device, compute_type=compute, local_files_only=True)
    except Exception as exc:  # noqa: BLE001
        msg = str(exc).lower()
        if any(x in msg for x in ("cublas", "cudnn", "cuda", "out of memory")):
            raise  # problema de GPU, não de arquivo: não adianta tentar baixar
        print(f"STT: {nome} não está completo no disco ({type(exc).__name__}: {str(exc)[:100]}); tentando baixar.", flush=True)
    return WhisperModel(nome, device=device, compute_type=compute)


ESPERA_VOLTA_S = 120.0   # s sem nenhum jogo antes de o Whisper voltar ao modelo grande na GPU (evita recarregar a cada abre/fecha do launcher)


class Transcritor:
    """Carrega o faster-whisper uma vez e transcreve áudio WAV do microfone."""

    def __init__(self, *, prompt: str, modelo: str = "large-v3-turbo", modelo_cpu: str = "small",
                 device: str = "auto", fabrica: Callable | None = None, cuda_ok: Callable | None = None,
                 jogo_aberto: Callable | None = None, arquivo_log: Path | str | None = None,
                 info: Callable[[str], None] = print, jogo_gpu: bool = False, espera_volta: float | None = None) -> None:
        self.prompt = prompt
        self.nome_gpu, self.nome_cpu = modelo, modelo_cpu
        self.device_pedido = (device or "auto").lower()
        self._fabrica = fabrica or _fabrica_padrao
        self._cuda_ok = cuda_ok or cuda_disponivel
        self._jogo_aberto = jogo_aberto or (lambda: None)
        self.arquivo_log = Path(arquivo_log) if arquivo_log else None
        self.info = info
        self.modelo = None
        self.device = None          # "cuda" ou "cpu" (onde está carregado agora)
        self.descricao = "não carregado"
        self.jogo_gpu = bool(jogo_gpu)   # com jogo aberto: modelo PEQUENO na GPU (~0,5 GB) em vez de ir para a CPU (lenta e disputa o processador com o jogo)
        self.espera_volta = ESPERA_VOLTA_S if espera_volta is None else float(espera_volta)   # s SEM jogo antes de voltar ao modelo grande
        self._sem_jogo_desde: float | None = None   # desde quando não há jogo (None = há jogo agora)
        self._leve_na_gpu = False   # está com o modelo pequeno na GPU por causa de um jogo?
        self.quer_gpu = False       # ficou na CPU só por causa de um jogo? então volta depois
        self._ultima_troca = 0.0
        self._falhas_volta = 0      # tentativas de voltar para a GPU que não deram certo
        self.max_log_bytes = 1_000_000  # o log gira (vira .1) ao passar disso
        self._trava = threading.RLock()  # transcrever e trocar de modelo nunca ao mesmo tempo (RLock: transcrever chama carregar/_acompanhar_jogo)

    # ---- carregar
    def _tentar(self, nome: str, device: str, compute: str) -> bool:
        """Carrega e faz uma transcrição curta de teste (a cuBLAS só é exigida no 1º uso)."""
        inicio = time.time()
        try:
            modelo = self._fabrica(nome, device, compute)
            segs, _ = modelo.transcribe(np.zeros(TAXA_STT, dtype="float32"), language="pt", beam_size=1)
            list(segs)
        except Exception as exc:  # falta de cuBLAS, VRAM, modelo não baixado...
            self.info(f"STT: {nome} em {device}/{compute} não deu certo ({type(exc).__name__}: {str(exc)[:120]}).")
            self.modelo = None   # 22/12: sem gc.collect() aqui (ver _descarregar)
            return False
        self.modelo, self.device = modelo, device
        self.descricao = f"{nome} ({device}, {compute})"
        self.info(f"STT pronto: {self.descricao} em {time.time() - inicio:.1f}s.")
        return True

    def _computes(self) -> tuple:
        """large-v3 completo: int8_float16 primeiro (cabe na VRAM do turbo em float16, ~1,7 GB); o turbo segue com float16."""
        if "large-v3" in self.nome_gpu and "turbo" not in self.nome_gpu:
            return ("int8_float16", "float16")
        return ("float16", "int8_float16")

    def carregar(self) -> str:
        """Escolhe e carrega o modelo. Devolve a descrição (ex.: 'large-v3-turbo (cuda, float16)')."""
        quer_cpu = self.device_pedido == "cpu"
        jogo = self._jogo_aberto()
        if jogo and self.jogo_gpu and self.device_pedido == "auto" and self._cuda_ok():
            for compute in ("int8_float16", "float16"):
                if self._tentar(self.nome_cpu, "cuda", compute):
                    self._leve_na_gpu = True
                    self.info(f"STT: {jogo} está aberto; uso o {self.nome_cpu} na GPU (~0,5 GB): mais rápido que na CPU e sem disputar o processador com o jogo.")
                    return self.descricao
        if not quer_cpu and (self.device_pedido == "cuda" or not jogo) and self._cuda_ok():
            for compute in self._computes():
                if self._tentar(self.nome_gpu, "cuda", compute):
                    return self.descricao
        elif not quer_cpu and jogo and self._cuda_ok():
            self.quer_gpu = True
            self.info(f"STT: {jogo} está aberto; ficando na CPU para não disputar a VRAM com o jogo.")
        if self._tentar(self.nome_cpu, "cpu", "int8"):
            if not quer_cpu and not jogo and self.device_pedido == "auto" and not self.quer_gpu:
                # a GPU falhou na partida (cuBLAS ainda não existia, Ollama atualizando...): tenta voltar depois,
                # no máximo duas vezes (_falhas_volta), em vez de ficar na CPU lenta até alguém reiniciar o Jarvis
                self.quer_gpu = True
                self._ultima_troca = time.time()
            return self.descricao
        raise RuntimeError("Não consegui carregar o faster-whisper nem na CPU.")

    def _descarregar(self) -> None:
        """Libera o modelo de verdade (a VRAM só volta se o ctranslate2 descarregar)."""
        modelo, self.modelo = self.modelo, None
        try:
            if modelo is not None and hasattr(getattr(modelo, "model", None), "unload_model"):
                modelo.model.unload_model()
        except Exception as exc:
            self.info(f"STT: não consegui descarregar o modelo ({exc}).")
        del modelo
        # 22/12: SEM gc.collect() explícito. Ele rodava na thread vigiar_jogo, logo depois do unload_model() do ctranslate2/CUDA, e
        # derrubou o Jarvis em 20/12 10:29 (0x80000003 "Garbage-collecting" em _descarregar; ficou ~8 h desligado ao abrir o jogo).
        # O unload_model() já devolve a VRAM; o resto o contador de referências libera sozinho.

    # ---- jogo aberto: sai da GPU / volta
    def _acompanhar_jogo(self, forcar: bool = False) -> None:
        if self.device_pedido != "auto":
            return
        jogo = self._jogo_aberto()
        agora = time.time()
        # 14/11: o jogo abriu/fechou/abriu em 75 s (launcher) e a cada volta o Whisper grande (1,9 GB, ~10 s de GPU) recarregava no meio da
        # abertura do jogo. Só volta ao grande depois de `espera_volta` s SEM jogo (o "modo normal" dito pelo Gian ignora a espera).
        if jogo:
            self._sem_jogo_desde = None
        elif self._sem_jogo_desde is None or forcar:
            self._sem_jogo_desde = agora - self.espera_volta if forcar else agora
        estavel = (not jogo) and self._sem_jogo_desde is not None and agora - self._sem_jogo_desde >= self.espera_volta
        if self._leve_na_gpu:   # está com o modelo pequeno na GPU por causa do jogo: volta ao grande quando o jogo fechar
            if estavel and agora - self._ultima_troca > 30:
                self._ultima_troca = agora
                if self._cuda_ok():
                    anterior = (self.modelo, self.device, self.descricao)
                    self.modelo = None
                    for compute in self._computes():
                        if self._tentar(self.nome_gpu, "cuda", compute):
                            self._leve_na_gpu = False
                            self._falhas_volta = 0
                            try:   # libera de verdade a VRAM do modelo pequeno (não depende do coletor de lixo)
                                if anterior[0] is not None and hasattr(getattr(anterior[0], "model", None), "unload_model"):
                                    anterior[0].model.unload_model()
                            except Exception as exc:  # noqa: BLE001
                                self.info(f"STT: não consegui descarregar o modelo pequeno ({exc}).")
                            self.info("STT: jogo fechou; voltei para o modelo grande na GPU.")
                            return
                    self.modelo, self.device, self.descricao = anterior   # não deu: segue com o pequeno
                    self._falhas_volta += 1
                    if self._falhas_volta >= 2:
                        self._leve_na_gpu = False
                        self.info("STT: não consegui voltar ao modelo grande; fico com o pequeno até reiniciar o Jarvis.")
            return
        if jogo and self.device == "cuda":
            if self.jogo_gpu and self._cuda_ok():
                self.info(f"STT: {jogo} abriu; troco para o {self.nome_cpu} na GPU (~0,5 GB) em vez do modelo grande.")
                self._descarregar()
                self._falhas_volta = 0
                self._ultima_troca = agora
                for compute in ("int8_float16", "float16"):
                    if self._tentar(self.nome_cpu, "cuda", compute):
                        self._leve_na_gpu = True
                        return
                self.info(f"STT: {self.nome_cpu} não coube na GPU; vou para a CPU.")
            else:
                self.info(f"STT: {jogo} abriu; saindo da GPU para a CPU ({self.nome_cpu}).")
                self._descarregar()
            self.quer_gpu = True
            self._falhas_volta = 0
            self._ultima_troca = agora
            if not self._tentar(self.nome_cpu, "cpu", "int8"):
                raise RuntimeError("faster-whisper não carregou na CPU")
        elif estavel and self.quer_gpu and self.device == "cpu" and agora - self._ultima_troca > 30:
            self._ultima_troca = agora
            if self._cuda_ok():
                anterior = (self.modelo, self.device, self.descricao)
                self.modelo = None
                for compute in self._computes():
                    if self._tentar(self.nome_gpu, "cuda", compute):
                        self.quer_gpu = False
                        self.info("STT: jogo fechou; voltei para a GPU.")
                        return
                self.modelo, self.device, self.descricao = anterior  # não deu: segue na CPU
                self._falhas_volta += 1
                if self._falhas_volta >= 2:  # GPU quebrada: para de recarregar o modelo de 1,6 GB a cada 30 s
                    self.quer_gpu = False
                    self.info("STT: não consegui voltar para a GPU; fico na CPU até reiniciar o Jarvis.")
            else:
                self.quer_gpu = False

    # ---- transcrever
    def transcrever(self, wav: bytes, registrar: bool = True, vad: bool = True, prompt: str | None = None) -> str:
        """registrar=False: não escreve no jarvis_log.txt (a escuta por voz transcreve falas que NÃO são para o Jarvis).
        vad=False: sem o filtro de voz do Whisper (a escuta por voz já cortou a fala por energia, e o filtro dele apagava
        um "Jarvis" curto e baixo). prompt: dica de vocabulário só desta chamada (padrão: a do Transcritor)."""
        with self._trava:   # o vigia do jogo pode trocar de modelo em outra thread: nunca no meio de uma transcrição
            if self.modelo is None:
                self.carregar()
            self._acompanhar_jogo()
            audio = para_float32_16k_mono(wav)
            inicio = time.time()
            segs, _ = self.modelo.transcribe(
                audio, language="pt", beam_size=5, vad_filter=vad,
                initial_prompt=self.prompt if prompt is None else prompt, condition_on_previous_text=False)
            texto = "".join(s.text for s in segs).strip()
        if registrar:
            self.registrar(texto, time.time() - inicio)
        return texto

    def acompanhar_jogo(self, forcar: bool = False) -> None:
        """Troca o modelo (grande <-> pequeno/CPU) AGORA, sem esperar a próxima fala. Chamado por uma thread de vigia e pelo "modo jogo".
        Sem isto o Whisper grande (~1,9 GB de VRAM) ficava na placa até alguém falar e o jogo perdia esse espaço (11/11).
        forcar=True ignora a espera de 30 s para voltar ao modelo grande (o Gian pediu "modo normal")."""
        with self._trava:
            if self.modelo is None:
                return
            if forcar:
                self._ultima_troca = 0.0
            self._acompanhar_jogo(forcar)

    def registrar(self, texto: str, segundos: float) -> None:
        """jarvis_log.txt: data/hora, tempo, modelo e o texto, para comparar antes e depois."""
        if self.arquivo_log is None:
            return
        linha = (f"{datetime.now():%Y-%m-%d %H:%M:%S}\t{segundos:.2f}s\t{self.descricao}\t{texto or '(vazio)'}\n")
        try:
            if self.arquivo_log.exists() and self.arquivo_log.stat().st_size > self.max_log_bytes:
                os.replace(self.arquivo_log, self.arquivo_log.with_name(self.arquivo_log.name + ".1"))
            with open(self.arquivo_log, "a", encoding="utf-8") as f:
                f.write(linha)
        except OSError:
            pass  # log é só ajuda: nunca derruba a transcrição
