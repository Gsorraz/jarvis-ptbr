"""Jarvis sempre ouvindo: diga "Hey Jarvis", fale a pergunta, ouça a resposta.

Usa o OpenJarvis instalado (Whisper para ouvir, Kokoro para falar, modelo do
Ollama para pensar, tudo pela config ~/.openjarvis/config.toml) e o
openWakeWord para detectar "Hey Jarvis".

Modos:
  jarvis-escuta              no terminal (mostra a conversa)
  jarvis-escuta --bandeja    em segundo plano, com ícone perto do relógio
                             (é assim que ele abre com o Windows)

Log do modo bandeja: %USERPROFILE%\\.openjarvis\\jarvis-escuta.log
"""

from __future__ import annotations

import collections
import io
import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

import numpy as np
import sounddevice as sd

import jarvis_agente
import jarvis_chamada
import jarvis_comandos as cmds
import jarvis_extras
import jarvis_hud
import jarvis_ia
import jarvis_pastas
import jarvis_stt

# ------------------------------------------------- reconhecimento de fala (EDITE AQUI)
# Dica de vocabulário para o Whisper (initial_prompt): nomes de programas e termos que ele erra.
# Acrescente o que você costuma falar; mantenha curto (o Whisper só lê ~200 palavras).
VOCABULARIO_STT = ("Comandos para o Jarvis em português: abrir Chrome, Spotify, Manager Gold, TomTicket, "
                   "Power BI, Supabase, Word, Excel, PowerPoint, Outlook, Discord, Steam, WhatsApp, YouTube, "
                   "Gmail, Helldivers, Rainbow Six, VS Code, desligar, pesquisar.")
TIMEOUT_CONVERSA = float(os.environ.get("JARVIS_TIMEOUT_MODELO", "90"))  # s esperando o modelo (textos longos, conversa)
TIMEOUT_MODELO_CURTO = 30.0  # s esperando o modelo em tarefas curtas (resumir, pesquisar, traduzir)
IA_INTERPRETA = os.environ.get("JARVIS_IA", "1") != "0"  # pedidos soltos: o modelo local traduz em comandos
STT_MODELO = os.environ.get("JARVIS_STT_MODELO", "large-v3-turbo")  # baixa do Hugging Face na 1ª vez (~1,6 GB)
STT_DEVICE = os.environ.get("JARVIS_STT_DEVICE", "auto")  # auto | cuda | cpu
# jarvis_log.txt: data/hora, tempo da transcrição, modelo e texto (fica ao lado deste arquivo)
ARQUIVO_JARVIS_LOG = Path(os.environ.get("JARVIS_LOG") or Path(__file__).resolve().parent / "jarvis_log.txt")

# ------------------------------------------------------------------ ajustes
LIMIAR = float(os.environ.get("JARVIS_LIMIAR", "0.4"))  # 0-1; maior = mais exigente. O nível de sensibilidade (abaixo) o troca na partida
PAUSA_FIM_FALA = float(os.environ.get("JARVIS_PAUSA_FIM", "1.2"))  # s de silêncio para dar a fala por encerrada (era 1,5)
CONVERSA_SEGUIDA = os.environ.get("JARVIS_SEGUIDA", "1") != "0"  # ouve de novo sem "Hey Jarvis"
MAX_SEGUIDAS = int(os.environ.get("JARVIS_MAX_SEGUIDAS", "2"))  # quantas retomadas seguidas, no máximo
ESPERA_SEGUIDA = 3.0  # segundos esperando a fala numa retomada (na 1ª vez, depois do "Hey Jarvis", são 5)


def eh_so_chamada(texto: str) -> bool:
    """O usuário só disse "Hey Jarvis"/"Jarvis" (na janela de continuação o detector não escuta)."""
    return bool(re.fullmatch(r"(?:(?:(?:hey|ei|oi|ok|ola|opa|e ai|fala) )*jarvis ?)+", cmds.norm(texto)))


def pode_seguir(seguidas: int) -> bool:
    """Depois de uma resposta do modelo, ouve de novo sem "Hey Jarvis"? Só até MAX_SEGUIDAS vezes
    seguidas: senão fala ao redor (TV, conversa) mantém o microfone aberto para sempre."""
    return CONVERSA_SEGUIDA and seguidas < MAX_SEGUIDAS
MAX_TURNOS_HISTORICO = 10
PASTA = Path.home() / ".openjarvis"
PASTA_MODELOS = PASTA / "wakeword"
ARQUIVO_LOG = PASTA / "jarvis-escuta.log"

# ---- sensibilidade do "Hey Jarvis": limite da nota do detector + ganho de volume SÓ para o detector (o áudio que vai
# para o reconhecimento de fala não muda). Mais sensível = acorda com voz mais baixa, mas também com mais ruído.
NIVEIS_SENSIBILIDADE = {"normal": (0.40, 1.0), "alta": (0.33, 2.0), "maxima": (0.27, 3.0)}
NOMES_NIVEL = {"normal": "normal", "alta": "alta", "maxima": "máxima"}
ORDEM_NIVEIS = ["normal", "alta", "maxima"]
NIVEL_PADRAO = "alta"   # o Gian precisava falar alto mesmo de headset (log 29/10: 33 chamadas fracas, notas 0,20-0,43)
ARQ_SENSIBILIDADE = PASTA / "jarvis-sensibilidade.json"
GANHO = 1.0

# ---- diagnóstico da chamada por voz (DESLIGADO por padrão): grava, num arquivo local, o que o Whisper ouviu em cada fala
# (inclusive as que não eram para o Jarvis) e as vezes em que a voz chegou perto do limite. Liga pelo ícone da bandeja por
# 10 minutos (ou JARVIS_DEPURAR_CHAMADA=1). O arquivo tem o que foi falado nesse tempo: apague depois de usar.
ARQ_DEPURAR = PASTA / "jarvis-chamada-debug.txt"
DEPURAR_ATE = 0.0


def depuracao_ativa() -> bool:
    return os.environ.get("JARVIS_DEPURAR_CHAMADA") == "1" or time.time() < DEPURAR_ATE


def ligar_depuracao(minutos: float = 10.0) -> str:
    global DEPURAR_ATE
    DEPURAR_ATE = time.time() + minutos * 60
    return f"Diagnóstico da chamada ligado por {minutos:.0f} minutos. O arquivo é {ARQ_DEPURAR}."


def depurar_chamada(ev: dict) -> None:
    if not depuracao_ativa():
        return
    try:
        if ARQ_DEPURAR.exists() and ARQ_DEPURAR.stat().st_size > 500_000:
            ARQ_DEPURAR.unlink()
        with open(ARQ_DEPURAR, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {jarvis_chamada.formatar_depuracao(ev)}\n")
    except OSError:
        pass


# ---- o teste de voz (calibrar-voz.ps1) cria este arquivo e o renova a cada 20 s: enquanto ele existe e é recente, o Jarvis
# fica pausado (senão acordaria no meio do teste). Se o teste for fechado à força, o arquivo "vence" sozinho em 2 minutos.
ARQ_CALIBRANDO = PASTA / "jarvis-calibrando.flag"
_calibrando_cache = [0.0, False]


def calibrando() -> bool:
    agora = time.time()
    if agora - _calibrando_cache[0] < 1.0:   # confere no máximo 1 vez por segundo (o laço do microfone roda a cada 80 ms)
        return _calibrando_cache[1]
    try:
        ativo = agora - ARQ_CALIBRANDO.stat().st_mtime < 120
    except OSError:
        ativo = False
    _calibrando_cache[0], _calibrando_cache[1] = agora, ativo
    return ativo


def pausado_agora() -> bool:
    return PAUSADO.is_set() or calibrando()


# ---- como o Jarvis é chamado: "voz" = só dizer "Jarvis" (o Whisper ouve; jarvis_chamada.py) | "detector" = "Hey Jarvis"
# (openWakeWord, leve, não transcreve nada). Com Helldivers 2/Rainbow Six abertos a escuta por voz para e vale o detector.
ARQ_ATIVACAO = PASTA / "jarvis-ativacao.json"
MODO_ATIVACAO = "voz"


def carregar_modo_ativacao(arquivo: Path | None = None) -> str:
    env = os.environ.get("JARVIS_ATIVACAO", "").strip().lower()
    if env in ("voz", "detector"):
        return env
    try:
        modo = json.loads((arquivo or ARQ_ATIVACAO).read_text("utf-8-sig")).get("modo")
    except Exception:  # noqa: BLE001
        modo = None
    return modo if modo in ("voz", "detector") else "voz"


def definir_modo_ativacao(modo: str, salvar: bool = True, arquivo: Path | None = None) -> str:
    global MODO_ATIVACAO
    if modo not in ("voz", "detector"):
        return "Modo desconhecido."
    MODO_ATIVACAO = modo
    if salvar:
        try:
            destino = arquivo or ARQ_ATIVACAO
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_text(json.dumps({"modo": modo}), encoding="utf-8")
        except OSError:
            pass
    return "Me chame dizendo só Jarvis." if modo == "voz" else "Me chame dizendo Hey Jarvis."


MODO_ATIVACAO = carregar_modo_ativacao()


def carregar_nivel(arquivo: Path | None = None) -> str:
    try:
        nivel = json.loads((arquivo or ARQ_SENSIBILIDADE).read_text("utf-8-sig")).get("nivel")
    except Exception:  # noqa: BLE001
        nivel = None
    return nivel if nivel in NIVEIS_SENSIBILIDADE else NIVEL_PADRAO


def aplicar_nivel(nivel: str, salvar: bool = True, arquivo: Path | None = None) -> str:
    """Troca o nível agora (vale na próxima espera pelo 'Hey Jarvis') e grava a escolha. Devolve o que falar."""
    global LIMIAR, GANHO
    if nivel not in NIVEIS_SENSIBILIDADE:
        return "Nível desconhecido. Diga normal, alta ou máxima."
    LIMIAR, GANHO = NIVEIS_SENSIBILIDADE[nivel]
    if salvar:
        try:
            destino = arquivo or ARQ_SENSIBILIDADE
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_text(json.dumps({"nivel": nivel}), encoding="utf-8")
        except OSError:
            pass
    return f"Sensibilidade {NOMES_NIVEL[nivel]}."


def nivel_atual() -> str:
    return next((n for n, (lim, gan) in NIVEIS_SENSIBILIDADE.items() if lim == LIMIAR and gan == GANHO), "personalizado")


def mudar_sensibilidade(acao: str) -> str:
    """acao: "mais", "menos" ou o nome de um nível. É o que a voz e o ícone da bandeja chamam."""
    atual = nivel_atual()
    if acao in NIVEIS_SENSIBILIDADE:
        return aplicar_nivel(acao)
    i = ORDEM_NIVEIS.index(atual) if atual in ORDEM_NIVEIS else ORDEM_NIVEIS.index(NIVEL_PADRAO)
    if acao == "mais":
        if i == len(ORDEM_NIVEIS) - 1:
            return "Já estou na sensibilidade máxima."
        return aplicar_nivel(ORDEM_NIVEIS[i + 1])
    if acao == "menos":
        if i == 0:
            return "Já estou na sensibilidade normal."
        return aplicar_nivel(ORDEM_NIVEIS[i - 1])
    return f"Estou na sensibilidade {NOMES_NIVEL.get(atual, atual)}."


def amplificar(bloco):
    """Ganho só para o detector do 'Hey Jarvis' (com limite para não estourar)."""
    if GANHO == 1.0:
        return bloco
    return np.clip(bloco.astype(np.float32) * GANHO, -32768, 32767).astype(np.int16)


if "JARVIS_LIMIAR" not in os.environ:   # JARVIS_LIMIAR, se existir, manda no limite (e o ganho fica em 1)
    aplicar_nivel(carregar_nivel(), salvar=False)

TAXA = 16000
BLOCO = 1280  # 80 ms, o tamanho que o openWakeWord espera

PAUSADO = threading.Event()  # ligado = não reage ao "Hey Jarvis"
FALA_LOCK = threading.RLock()  # lembretes falam de outra thread


def quer_sair(texto: str) -> bool:
    """"Pode parar" / "tchau Jarvis" / só "desligar" ou "encerrar".
    "Desligar o computador" NÃO é sair: é comando do PC."""
    n = cmds.norm(texto)
    return (n in ("pode parar", "pode parar jarvis", "jarvis pode parar", "tchau jarvis", "tchau")
            or "tchau jarvis" in n
            or n in ("desligar", "encerrar", "desligar jarvis", "encerrar jarvis"))


def info(msg: str) -> None:
    print(msg, flush=True)


# ------------------------------------------------------------- bandeja
class Bandeja:
    """Ícone na área de notificação. Sem pystray, vira um no-op."""

    CORES = {
        "carregando": (128, 128, 128),
        "aguardando": (40, 160, 90),
        "ouvindo": (30, 120, 230),
        "pensando": (230, 160, 20),
        "falando": (150, 70, 210),
        "pausado": (90, 90, 90),
        "erro": (210, 50, 50),
    }

    def __init__(self, ativo: bool) -> None:
        self.icone = None
        self.hud = None  # pop-up animado (jarvis_hud.Hud), ligado no main()
        self.testar_voz = None  # função que fala uma frase de teste, ligada no main()
        self.agente = None  # jarvis_agente.Agente (nanobot), ligado no main()
        self.estado = "carregando"
        if not ativo:
            return
        import pystray  # type: ignore[import-not-found]

        self._pystray = pystray
        menu = pystray.Menu(
            pystray.MenuItem(lambda _i: f"Jarvis: {self.estado}", None, enabled=False),
            pystray.MenuItem("Pausar escuta", self._alternar_pausa,
                             checked=lambda _i: PAUSADO.is_set()),
            *self._itens_voz(),
            pystray.MenuItem("Mostrar efeito na tela", self._alternar_hud,
                             checked=lambda _i: bool(self.hud and self.hud.habilitado)),
            pystray.MenuItem("Agente com ferramentas (nanobot)", self._alternar_agente,
                             checked=lambda _i: bool(self.agente and self.agente.ligado)),
            pystray.MenuItem("Indicador na tela (sempre por cima)", pystray.Menu(
                *[pystray.MenuItem(jarvis_hud.NOMES_MODO_IND[m_], self._indicador_modo(m_),
                                   checked=(lambda m_: lambda _i: bool(self.hud and self.hud.ind["modo"] == m_))(m_), radio=True)
                  for m_ in jarvis_hud.MODOS_INDICADOR],
                pystray.Menu.SEPARATOR,
                *[pystray.MenuItem(jarvis_hud.NOMES_CANTO[c_].capitalize(), self._indicador_canto(c_),
                                   checked=(lambda c_: lambda _i: bool(self.hud and self.hud.ind["canto"] == c_))(c_), radio=True)
                  for c_ in jarvis_hud.CANTOS],
                pystray.Menu.SEPARATOR,
                *[pystray.MenuItem(t_.capitalize(), self._indicador_tamanho(t_),
                                   checked=(lambda t_: lambda _i: bool(self.hud and self.hud.ind["tamanho"] == t_))(t_), radio=True)
                  for t_ in jarvis_hud.TAMANHOS])),
            pystray.MenuItem("Diagnóstico da chamada por voz (10 min)", self._ligar_diagnostico,
                             checked=lambda _i: depuracao_ativa()),
            pystray.MenuItem("Como me chamar", pystray.Menu(
                pystray.MenuItem("Só \"Jarvis\" (o Whisper ouve o microfone)", self._escolher_ativacao("voz"),
                                 checked=lambda _i: MODO_ATIVACAO == "voz", radio=True),
                pystray.MenuItem("\"Hey Jarvis\" (detector leve, não transcreve nada)", self._escolher_ativacao("detector"),
                                 checked=lambda _i: MODO_ATIVACAO == "detector", radio=True))),
            pystray.MenuItem("Sensibilidade do Hey Jarvis", pystray.Menu(
                pystray.MenuItem("Normal (menos chamadas por engano)", self._escolher_sensibilidade("normal"),
                                 checked=lambda _i: nivel_atual() == "normal", radio=True),
                pystray.MenuItem("Alta (padrão)", self._escolher_sensibilidade("alta"),
                                 checked=lambda _i: nivel_atual() == "alta", radio=True),
                pystray.MenuItem("Máxima (voz bem baixa)", self._escolher_sensibilidade("maxima"),
                                 checked=lambda _i: nivel_atual() == "maxima", radio=True))),
            pystray.MenuItem("Modo do agente", pystray.Menu(
                pystray.MenuItem("Automático (local; nuvem de reserva)", self._escolher_modo("auto"),
                                 checked=lambda _i: self._modo_atual() == "auto", radio=True),
                pystray.MenuItem("Só local (offline)", self._escolher_modo("local"),
                                 checked=lambda _i: self._modo_atual() == "local", radio=True),
                pystray.MenuItem("Nuvem primeiro (online)", self._escolher_modo("nuvem"),
                                 checked=lambda _i: self._modo_atual() == "nuvem", radio=True))),
            pystray.MenuItem("Abrir log", self._abrir_log),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Sair", self._sair),
        )
        self.icone = pystray.Icon("jarvis_escuta", self._imagem("carregando"),
                                  "Jarvis: carregando...", menu)
        self.icone.run_detached()

    def _imagem(self, estado: str):
        from PIL import Image, ImageDraw  # type: ignore[import-not-found]

        cor = self.CORES.get(estado, (128, 128, 128))
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((2, 2, 62, 62), fill=cor + (255,))
        d.ellipse((16, 16, 48, 48), outline=(255, 255, 255, 255), width=5)
        d.ellipse((27, 27, 37, 37), fill=(255, 255, 255, 255))
        return img

    def set(self, estado: str) -> None:
        self.estado = estado
        if self.hud is not None:
            self.hud.set(estado)
        if self.icone is None:
            return
        try:
            self.icone.icon = self._imagem(estado)
            self.icone.title = f"Jarvis: {estado}"
            self.icone.update_menu()
        except Exception:
            pass

    def _alternar_pausa(self, _icone, _item) -> None:
        if PAUSADO.is_set():
            PAUSADO.clear()
            self.set("aguardando")
        else:
            PAUSADO.set()
            self.set("pausado")

    def _alternar_agente(self, _icone, _item) -> None:
        if self.agente is not None:
            info("Agente com ferramentas: " + ("ligado" if self.agente.alternar() else "desligado (conversa simples)"))

    def _indicador_modo(self, modo: str):
        def acao(_icone, _item):
            if self.hud is not None:
                self.hud.configurar_indicador(modo=modo)
        return acao

    def _indicador_canto(self, canto: str):
        def acao(_icone, _item):
            if self.hud is not None:
                self.hud.configurar_indicador(canto=canto)
        return acao

    def _indicador_tamanho(self, tamanho: str):
        def acao(_icone, _item):
            if self.hud is not None:
                self.hud.configurar_indicador(tamanho=tamanho)
        return acao

    def _ligar_diagnostico(self, _icone, _item) -> None:
        info(ligar_depuracao())

    def _escolher_ativacao(self, modo: str):
        def acao(_icone, _item):
            info(definir_modo_ativacao(modo))
        return acao

    def _escolher_sensibilidade(self, nivel: str):
        def acao(_icone, _item):
            info(aplicar_nivel(nivel))
        return acao

    def _modo_atual(self) -> str:
        return self.agente.modo if self.agente is not None else "auto"

    def _escolher_modo(self, modo: str):
        def acao(_icone, _item):
            if self.agente is not None:
                info(self.agente.definir_modo(modo))
        return acao

    def _itens_voz(self) -> list:
        """Submenu "Voz": Dora/Alex/Santa, velocidade e "Testar voz" (some se vozes/ não existir)."""
        try:
            from vozes import config_voz
        except ImportError:
            return []
        pystray = self._pystray

        def escolher(nome):
            def acao(_icone, _item):
                try:
                    config_voz.trocar_voz(nome)
                except OSError as exc:  # config somente leitura, disco cheio...
                    info(f"Não consegui gravar a voz: {exc}")
                self._atualizar_menu()
            return acao

        def marcada(nome):
            return lambda _i: config_voz.carregar()["voz"] == config_voz.achar_voz(nome)

        def velocidade(delta):
            def acao(_icone, _item):
                try:
                    config_voz.ajustar_velocidade(delta=delta)
                except OSError as exc:
                    info(f"Não consegui gravar a velocidade: {exc}")
                self._atualizar_menu()
            return acao

        itens = [pystray.MenuItem(f"{nome.capitalize()} ({dados[2]})", escolher(nome),
                                  checked=marcada(nome), radio=True)
                 for nome, dados in config_voz.VOZES.items()]
        itens += [
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Falar mais rápido", velocidade(config_voz.VEL_PASSO)),
            pystray.MenuItem("Falar mais devagar", velocidade(-config_voz.VEL_PASSO)),
            pystray.MenuItem(lambda _i: f"Velocidade: {config_voz.carregar()['velocidade']:.1f}",
                             None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Testar voz", self._testar_voz),
        ]
        return [pystray.MenuItem("Voz", pystray.Menu(*itens))]

    def _atualizar_menu(self) -> None:
        if self.icone is not None:
            try:
                self.icone.update_menu()
            except Exception:
                pass

    def _testar_voz(self, _icone, _item) -> None:
        if self.testar_voz is not None:
            self.testar_voz()

    def _alternar_hud(self, _icone, _item) -> None:
        if self.hud is not None:
            self.hud.alternar()

    def _abrir_log(self, _icone, _item) -> None:
        try:
            os.startfile(str(ARQUIVO_LOG))  # type: ignore[attr-defined]
        except Exception:
            pass

    def _sair(self, _icone, _item) -> None:
        try:
            self.icone.stop()
        finally:
            os._exit(0)


def instancia_unica() -> bool:
    """Impede dois Jarvis disputando o microfone."""
    if os.name != "nt":
        return True
    import ctypes

    k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    k32.CreateMutexW(None, False, "Global\\JarvisEscutaOpenJarvis")
    return k32.GetLastError() != 183  # ERROR_ALREADY_EXISTS


# ------------------------------------------------------------- wake word
def carregar_wakeword():
    from openwakeword.model import Model  # type: ignore[import-not-found]
    from openwakeword.utils import download_models  # type: ignore[import-not-found]

    PASTA_MODELOS.mkdir(parents=True, exist_ok=True)
    arquivo = PASTA_MODELOS / "hey_jarvis_v0.1.onnx"
    if not arquivo.exists() or not (PASTA_MODELOS / "embedding_model.onnx").exists():
        info("Baixando o modelo do 'Hey Jarvis' (~5 MB, só na primeira vez)...")
        download_models(["hey_jarvis"], target_directory=str(PASTA_MODELOS))
    return Model(
        wakeword_models=[str(arquivo)],
        inference_framework="onnx",
        melspec_model_path=str(PASTA_MODELOS / "melspectrogram.onnx"),
        embedding_model_path=str(PASTA_MODELOS / "embedding_model.onnx"),
    )


PARAR_FALA = threading.Event()        # pede para cortar a fala que está tocando
INTERROMPIDO = {"ts": 0.0}            # quando um "Hey Jarvis" cortou a fala: a próxima espera já vale como chamada
NOTA_INTERROMPER = 0.75               # mais exigente que o limite normal: a própria voz dele não pode se cortar
_WAKE_FALA: dict = {"modelo": None, "falhou": False}


def chamado_durante_a_fala() -> bool:
    """True (uma vez) se o 'Hey Jarvis' veio no meio da última fala."""
    valeu = time.time() - INTERROMPIDO["ts"] < 20
    INTERROMPIDO["ts"] = 0.0
    return valeu


def vigiar_interrupcao(modelo, fim: threading.Event) -> bool:
    """Enquanto o Jarvis fala, ouve o microfone: um 'Hey Jarvis' forte corta a fala. True = interrompeu."""
    fila: "queue.Queue[np.ndarray]" = queue.Queue()

    def callback(indata, frames, tempo, status):  # noqa: ARG001
        fila.put(indata[:, 0].copy())

    modelo.reset()
    with sd.InputStream(samplerate=TAXA, channels=1, dtype="int16", blocksize=BLOCO, callback=callback):
        descartar = 3
        while not fim.is_set():
            try:
                bloco = fila.get(timeout=0.2)
            except queue.Empty:
                continue
            if descartar:
                descartar -= 1
                continue
            if max(modelo.predict(amplificar(bloco)).values()) >= NOTA_INTERROMPER:
                if fim.is_set():   # a fala já acabou: não corta a próxima
                    return False
                INTERROMPIDO["ts"] = time.time()
                PARAR_FALA.set()
                info("Fala interrompida: ouvi 'Hey Jarvis' no meio da resposta.")
                return True
    return False


def _vigia_da_fala(fim: threading.Event) -> None:
    try:
        if _WAKE_FALA["modelo"] is None:
            _WAKE_FALA["modelo"] = carregar_wakeword()   # segundo modelo: o da escuta principal não é compartilhado
        vigiar_interrupcao(_WAKE_FALA["modelo"], fim)
    except Exception as exc:  # noqa: BLE001 (sem microfone/modelo: a fala toca normalmente)
        if not _WAKE_FALA["falhou"]:
            _WAKE_FALA["falhou"] = True
            info(f"Interromper a fala por voz indisponível: {exc}")


def tocar_amostras(amostras, sr: int) -> None:
    """Toca e espera acabar, com limite de tempo (sd.wait() puro trava se o dispositivo de áudio sumir).
    Falas longas: uma thread ouve o microfone e um 'Hey Jarvis' (ou PARAR_FALA) corta o áudio."""
    PARAR_FALA.clear()
    vigia_fim = threading.Event()
    if (len(amostras) / sr > 2.0 and os.environ.get("JARVIS_INTERROMPER", "1") != "0"
            and not _WAKE_FALA["falhou"] and not pausado_agora()):
        threading.Thread(target=_vigia_da_fala, args=(vigia_fim,), daemon=True).start()
    sd.play(amostras, sr)
    fim = time.time() + len(amostras) / sr + 3.0
    try:
        while time.time() < fim and sd.get_stream().active and not PARAR_FALA.is_set():
            time.sleep(0.05)
    except Exception:  # sem stream ativo = já terminou
        pass
    vigia_fim.set()
    sd.stop()


def carregar_voz_nova():
    """Kokoro ONNX (vozes/voz_kokoro.py), carregado UMA vez no início.
    Devolve o módulo, ou None se faltar o pacote ou o modelo (fica a voz do OpenJarvis)."""
    try:
        from vozes import config_voz, voz_kokoro

        if not voz_kokoro.disponivel():
            info("Kokoro ONNX indisponível (pacote ou arquivos do modelo ausentes); "
                 "usando a voz do OpenJarvis.")
            return None
        inicio = time.time()
        voz_kokoro.aquecer()
        cfg = config_voz.carregar()
        info(f"Voz Kokoro ONNX pronta em {time.time() - inicio:.1f}s "
             f"(voz {cfg['voz']}, velocidade {cfg['velocidade']}).")
        return voz_kokoro
    except Exception as exc:
        info(f"Kokoro ONNX falhou ao carregar ({exc}); usando a voz do OpenJarvis.")
        return None


NOTA_SEGURA = 0.40   # nota do detector a partir da qual a chamada vale sem conferir com o Whisper
# (era 0.60: com o jogo aberto o Whisper roda na CPU, o modelo "small" não ouvia o "Jarvis" de chamadas reais com nota
# 0.40-0.60 e elas eram descartadas; 0.40 é o limite do nível "normal", que sempre valeu sem conferência)


def esperar_hey_jarvis(modelo, confirmar=None) -> None:
    """Bloqueia até ouvir 'Hey Jarvis'. Fecha o microfone ao sair.
    confirmar(audio_int16) -> bool: com nota entre o limite e NOTA_SEGURA, o Whisper confere os últimos ~2,8 s antes de
    acordar; se não ouviu "Jarvis", segue esperando SEM bipe (log 1/11: 24 de 35 acordares do detector eram falsos)."""
    fila: "queue.Queue[np.ndarray]" = queue.Queue()
    anel: "collections.deque" = collections.deque(maxlen=int(2.8 * TAXA / BLOCO))

    def callback(indata, frames, tempo, status):  # noqa: ARG001
        fila.put(indata[:, 0].copy())

    modelo.reset()
    with sd.InputStream(samplerate=TAXA, channels=1, dtype="int16",
                        blocksize=BLOCO, callback=callback):
        descartar = 6  # ~0,5 s iniciais (eco da última resposta)
        ultimo_aviso = 0.0
        parados = 0
        while True:
            try:
                bloco = fila.get(timeout=10)
                parados = 0
            except queue.Empty:  # o microfone parou de entregar áudio
                parados += 1
                info("Aviso: o microfone não está entregando áudio (desconectado ou em uso por outro programa?).")
                if parados >= 3:  # 30 s sem áudio: sai para o laço principal reabrir o microfone
                    raise RuntimeError("microfone sem áudio por 30 s; reabrindo")
                continue
            anel.append(bloco)
            if descartar:
                descartar -= 1
                continue
            if pausado_agora():
                modelo.reset()
                continue
            nota = max(modelo.predict(amplificar(bloco)).values())
            if nota >= LIMIAR:
                if confirmar is not None and nota < NOTA_SEGURA:
                    try:
                        valeu = bool(confirmar(np.concatenate(list(anel))))
                    except Exception:  # noqa: BLE001 (sem como conferir: vale, como antes)
                        valeu = True
                    if not valeu:
                        info(f"Chamada fraca descartada (nota {nota:.2f}): o Whisper não ouviu \"Jarvis\".")
                        modelo.reset()
                        anel.clear()
                        continue
                info(f"'Hey Jarvis' detectado (nota {nota:.2f}, limiar {LIMIAR:.2f}).")
                return
            # quase deu: ajuda a diagnosticar "falei e ele não respondeu" (no máx. 1 linha a cada 4 s)
            if nota >= 0.2 and time.time() - ultimo_aviso > 4:
                ultimo_aviso = time.time()
                info(f"Ouvi algo parecido com 'Hey Jarvis', mas fraco (nota {nota:.2f}, precisa de {LIMIAR:.2f}). "
                     "Fale em inglês, 'rêi djárvis', ou use o ícone da bandeja > Sensibilidade (ou diga: mais sensível).")


# ------------------------------------------------------------------ sons
def bip(freq: float = 880, dur: float = 0.12) -> None:
    from openjarvis.speech.voice_io import play_wav

    with FALA_LOCK:
        _bip_sem_trava(freq, dur, play_wav)


def _onda_bip(notas: list, amp: float = 0.3, lead: float = 0.0) -> bytes:
    """WAV mono 24 kHz com as notas [(Hz, segundos), ...]; `lead` = silêncio antes (acorda o DAC do headset USB)."""
    partes = [np.zeros(int(24000 * lead), dtype=np.int16)] if lead else []
    for freq, dur in notas:
        t = np.arange(int(24000 * dur)) / 24000
        env = np.minimum(1, np.minimum(t, dur - t) * 40)
        partes.append((amp * env * np.sin(2 * math.pi * freq * t) * 32767).astype(np.int16))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(np.concatenate(partes).tobytes())
    return buf.getvalue()


def _bip_sem_trava(freq: float, dur: float, play_wav) -> None:
    play_wav(_onda_bip([(freq, dur)]), sample_rate=24000)


def bip_ouvindo() -> None:
    """"Estou ouvindo": duas notas subindo (0,3 s), mais fortes, com 0,18 s de silêncio antes. O bipe antigo (0,12 s) o headset
    USB do Gian engolia: o áudio dele só "acorda" depois de uns 0,2 s sem som, e as respostas faladas, longas, ele ouvia."""
    from openjarvis.speech.voice_io import play_wav

    with FALA_LOCK:
        play_wav(_onda_bip([(784, 0.14), (1175, 0.16)], amp=0.5, lead=0.18), sample_rate=24000)


def limpar_para_fala(texto: str) -> str:
    texto = re.sub(r"```.*?```", " (código na tela) ", texto, flags=re.S)
    texto = re.sub(r"[*_#`>|]+", "", texto)
    texto = re.sub(r"^\s*[-•]\s+", "", texto, flags=re.M)
    texto = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", texto)
    return re.sub(r"\s+", " ", texto).strip()


# --------------------------------------------------------- comandos de voz
# Ações locais e seguras: abrir programas do Menu Iniciar, abrir sites e
# pesquisar. Nada de executar comandos arbitrários.
SITES = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
    "email": "https://mail.google.com",
    "whatsapp web": "https://web.whatsapp.com",
    "netflix": "https://www.netflix.com",
    "github": "https://github.com",
    "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "drive": "https://drive.google.com",
    "google drive": "https://drive.google.com",
    "agenda": "https://calendar.google.com",
    "maps": "https://maps.google.com",
    "mapa": "https://maps.google.com",
    "instagram": "https://www.instagram.com",
    "linkedin": "https://www.linkedin.com",
}
APELIDOS_APPS = {
    "chrome": "google chrome",
    "navegador": "google chrome",
    "google chrome": "google chrome",
    "zap": "whatsapp",
    "vscode": "visual studio code",
    "vs code": "visual studio code",
    "code": "visual studio code",
    "explorador de arquivos": "explorador de arquivos",
    "explorer": "explorador de arquivos",
    "arquivos": "explorador de arquivos",
    "pastas": "explorador de arquivos",
    "calculadora": "calculadora",
    "bloco de notas": "bloco de notas",
    "notepad": "bloco de notas",
    "configuracoes": "configuracoes",
    "configuracao": "configuracoes",
    "terminal": "terminal",
    "powershell": "windows powershell",
    "spotify": "spotify",
    "discord": "discord",
    "teamviewer": "teamviewer",
    "excel": "excel",
    "word": "word",
    "outlook": "outlook",
}
VERBO_ABRIR = r"(?:abr[aei]r?|abre|inici[ae]r?|execut[ae]r?|lig[ae]r?|rod[ae]r?|carreg[ae]r?)"
_APPS_CACHE: dict | None = None


_norm = cmds.norm


def apps_instalados() -> dict:
    """{nome normalizado: AppID} do Menu Iniciar (programas e apps da Store)."""
    global _APPS_CACHE
    if _APPS_CACHE is not None:
        return _APPS_CACHE
    _APPS_CACHE = {}
    if os.name != "nt":
        return _APPS_CACHE
    import json

    try:
        saida = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
            capture_output=True, timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.decode("utf-8", "replace")
        dados = json.loads(saida or "[]")
        if isinstance(dados, dict):
            dados = [dados]
        for app in dados:
            nome, appid = app.get("Name") or "", app.get("AppID") or ""
            if nome and appid:
                _APPS_CACHE.setdefault(_norm(nome), (nome, appid))
    except Exception as exc:
        info(f"Não consegui listar os apps do Menu Iniciar: {exc}")
    return _APPS_CACHE


def gerar_com_prazo(motor, mensagens, modelo: str, temperatura: float, max_tokens: int, prazo: float) -> dict:
    """motor.generate com prazo: o cliente do Ollama espera até 30 min, e isso congelaria o Jarvis inteiro.
    TODA chamada ao modelo passa por aqui (conversa, ditado, tradução, resumo, pesquisa, interpretação)."""
    return jarvis_ia.com_limite(
        lambda: motor.generate(mensagens, model=modelo, temperature=temperatura, max_tokens=max_tokens), prazo)


def transcrever_com_reserva(transcritor, stt, audio: bytes, idioma: str, avisar=print, registrar: bool = True,
                            extra: dict | None = None) -> str:
    """Texto falado: faster-whisper próprio (GPU) e, se ele falhar, o reconhecimento do OpenJarvis.
    Descarta o eco do vocabulário (o Whisper devolvendo o próprio prompt em ruído).
    registrar=False: não grava no jarvis_log.txt (escuta por voz: falas que não são para o Jarvis)."""
    texto = ""
    if transcritor is not None:
        try:
            if registrar and not extra:
                texto = transcritor.transcrever(audio)
            else:   # escuta por voz: registrar=False e a dica "Jarvis." (o filtro de voz do Whisper continua ligado)
                texto = transcritor.transcrever(audio, **({"registrar": registrar} | (extra or {})))
        except Exception as exc:
            avisar(f"STT próprio falhou ({exc}); usando o do OpenJarvis.")
            texto = stt.transcribe(audio, format="wav", language=idioma).text.strip()
    else:
        texto = stt.transcribe(audio, format="wav", language=idioma).text.strip()
    return "" if eco_do_vocabulario(texto) else texto


def eco_do_vocabulario(texto: str) -> bool:
    """O Whisper às vezes devolve a própria dica (initial_prompt) quando só ouve ruído/silêncio.
    Isso NÃO pode virar comando: descarta."""
    n, p = _norm(texto), _norm(VOCABULARIO_STT)
    return len(n) >= 18 and (n in p or n.startswith(p[:24]))


def ajustar_vocabulario(stt) -> bool:
    """Faz toda transcrição levar o VOCABULARIO_STT como dica de grafia."""
    try:
        modelo = stt._ensure_model()  # noqa: SLF001
        original = modelo.transcribe

        def com_vocabulario(*args, **kwargs):
            kwargs.setdefault("initial_prompt", VOCABULARIO_STT)
            return original(*args, **kwargs)

        modelo.transcribe = com_vocabulario
        return True
    except Exception as exc:
        info(f"Não consegui passar o vocabulário ao Whisper ({exc}); sigo sem ele.")
        return False


def _fonetica(s: str) -> str:
    """Aproxima a escrita do som: "kromi", "crome", "chrome" ficam parecidos."""
    s = _norm(s).replace(" ", "")
    for a, b in (("ch", "c"), ("sh", "x"), ("ph", "f"), ("qu", "c"), ("k", "c"), ("y", "i"), ("w", "u")):
        s = s.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", s)


def _resolver_app(a: str):
    import difflib

    apps = apps_instalados()
    if a in apps:
        return apps[a]
    candidatos = [n for n in apps if n.startswith(a + " ") or n.endswith(" " + a) or f" {a} " in f" {n} "]
    if candidatos:
        return apps[min(candidatos, key=len)]
    # só erro de digitação (calculadoras/calculadora); 0,75 deixava "relatório" abrir o Relógio
    perto = difflib.get_close_matches(a, list(apps), n=1, cutoff=0.85)
    return apps[perto[0]] if perto else None


def achar_app(alvo: str):
    """Casamento pelo nome (exato, contido ou parecido na escrita). Não adivinha pelo som."""
    a = _norm(alvo)
    a = APELIDOS_APPS.get(a, a)
    return _resolver_app(a)


# programas de nome em inglês que o Whisper (pt) escreve errado; só estes entram na comparação pelo som
MARCAS_EN = {"chrome", "google", "word", "excel", "powerpoint", "outlook", "spotify", "discord", "steam",
             "whatsapp", "teamviewer", "edge", "telegram", "zoom", "teams", "onenote", "notepad", "code"}


# palavras comuns que NÃO são nome de programa: nem perguntar "você quis dizer...?"
PALAVRAS_COMUNS = {"tela", "telas", "janela", "janelas", "pasta", "pastas", "porta", "time", "tempo", "carta", "chave"}


def achar_app_pelo_som(alvo: str):
    """Último recurso: "kromi", "crompe", "navegador crob" -> Chrome. Só entre APELIDOS_APPS e apps
    de MARCAS_EN, com a mesma primeira letra (som). Quem chama deve CONFIRMAR com o usuário."""
    import difflib

    a = re.sub(r"^(?:navegador|browser|programa|aplicativo|app) ", "", _norm(alvo))
    if len(a) < 4 or " " in a or a in PALAVRAS_COMUNS:
        return None
    sons: dict = {}
    for apelido, nome in APELIDOS_APPS.items():
        if nome.split(" ")[0] in MARCAS_EN:  # só nomes em inglês ("chrome", "spotify"), não "calculadora"/"pastas"
            sons.setdefault(_fonetica(apelido), nome)
    for nome in apps_instalados():
        primeiro = nome.split(" ")[0]
        if primeiro in MARCAS_EN:
            sons.setdefault(_fonetica(nome), nome)
            sons.setdefault(_fonetica(primeiro), nome)
    alvo_f = _fonetica(a)
    candidatos = [k for k in sons if k[:1] == alvo_f[:1]]
    # palavra curta ("crob") aceita mais diferença; palavra longa ("sistema") exige parecer bastante
    corte = 0.66 if len(alvo_f) <= 6 else 0.78
    perto = difflib.get_close_matches(alvo_f, candidatos, n=1, cutoff=corte)
    return _resolver_app(sons[perto[0]]) if perto else None


def abrir_url(url: str) -> None:
    import webbrowser

    webbrowser.open(url)


def abrir_app(appid: str) -> None:
    subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{appid}"])


def tentar_comando(texto: str, ctx: "cmds.Contexto | None" = None) -> str | None:
    """Se a fala for um comando, executa e devolve o que falar ("" = sem fala);
    se não for comando, devolve None."""
    from urllib.parse import quote_plus

    fala = cmds.Fala(texto)
    resposta = cmds.tratar(fala, ctx or cmds.Contexto())
    if resposta is not None:
        return resposta
    t = fala.t

    m = re.match(r"^(?:toc[ae]r?|coloc[ae]r?|bot[ae]r?|ponha|poe) (?:a |o |uma |um )?(?:musica )?(.+?)(?: no youtube)?$", t)
    if m and "youtube" in t:
        busca = m.group(1)
        if not cmds.guarda_jogo(ctx or cmds.Contexto(), "abrir o navegador"):
            return "Ok, não abri."
        abrir_url("https://www.youtube.com/results?search_query=" + quote_plus(busca))
        return "Procurando no YouTube."

    # "procura meu celular" não é busca na web: procura/busca só com "no Google/na internet/no YouTube"
    m = re.match(r"^(?:pesquis[ae]r?|googl[ae]r?|(?:procur[ae]r?|busc[ae]r?)(?= .+ (?:no google|na internet|no youtube)$))"
                 r" (?:por |sobre )?(.+?)(?: no google| na internet| no youtube)?$", t)
    if m:
        busca = m.group(1)
        if t.endswith("no youtube"):
            if not cmds.guarda_jogo(ctx or cmds.Contexto(), "abrir o navegador"):
                return "Ok, não abri."
            abrir_url("https://www.youtube.com/results?search_query=" + quote_plus(busca))
            return "Procurando no YouTube."
        if not cmds.guarda_jogo(ctx or cmds.Contexto(), "abrir o navegador"):
            return "Ok, não abri."
        abrir_url("https://www.google.com/search?q=" + quote_plus(busca))
        return "Pesquisando no Google."

    m = re.match(rf"^({VERBO_ABRIR}) (?:o |a |os |as |um |uma |meu |minha )?(.+)$", t)
    if not m:
        return None
    verbo_abrir = m.group(1).startswith("abr")
    bruto = re.sub(r"^(?:site|app|aplicativo|programa) (?:do |da |de )?", "", m.group(2)).strip()
    bruto = re.sub(r" (?:pra mim|para mim|agora|ai|jarvis)$", "", bruto)
    bruto = re.sub(r"^navegador (?=firefox|chrome|edge|brave|opera|vivaldi)", "", bruto)   # log: "abrir o navegador Firefox" x3

    class Cancelado(Exception):
        pass

    def liberar() -> None:
        """Com Helldivers 2/Rainbow Six abertos, abrir janela nova pede confirmação."""
        if not cmds.guarda_jogo(ctx or cmds.Contexto(), "abrir isso"):
            raise Cancelado()

    def abrir_um(alvo: str):
        """Abre site/app/domínio; devolve o nome falado ou None se não achou."""
        if alvo in SITES:
            liberar()
            abrir_url(SITES[alvo])
            return f"o {alvo}"
        app = achar_app(alvo)
        if app:
            nome, appid = app
            liberar()
            abrir_app(appid)
            return re.sub(r"\s*\(.*?\)", "", nome).strip()
        if re.match(r"^[a-z0-9-]+(?: ponto| \.)? ?(?:com|com br|net|org|br)$", alvo):
            dominio = re.sub(r" ?ponto ?", ".", alvo).replace(" ", ".")
            liberar()
            abrir_url("https://" + dominio)
            return dominio
        return None

    # "abre o Chrome e o Spotify": tenta o texto inteiro; se não achar, abre cada parte
    try:
        # "abre o spotify e dá play": abre e manda o play (o Spotify é aberto e esperado pela própria API se precisar)
        mp = re.match(r"^(.+?) e (?:(?:da|dar) play|play|continu\w+|retom\w+|reproduz\w*|toca(?:r)?(?: (?:a |o )?(?:musica|spotify|som))?)$", bruto)
        if mp and verbo_abrir:
            if re.search(r"spotify|music|deezer|vlc|youtube|tidal|player|som$", cmds.norm(mp.group(1))):   # "abre o word e toca" não é play
                nome = abrir_um(mp.group(1))
                if nome:
                    r_play = cmds.tratar(cmds.Fala("continua"), ctx or cmds.Contexto())
                    return f"Abrindo {nome}." + (f" {r_play}" if r_play else "")
        nome = abrir_um(bruto)
        if nome:
            return f"Abrindo {nome}."
        partes = [p for p in re.split(r" e (?:o |a |os |as )?", bruto) if p]
        if len(partes) > 1 and all(achar_app(p) or p in SITES for p in partes):
            return "Abrindo " + " e ".join(abrir_um(p) for p in partes) + "."
        # nada casou pelo nome: tenta pelo som ("kromi" -> Chrome), mas SEMPRE confirmando
        som = achar_app_pelo_som(bruto) if verbo_abrir else None
        if som:
            nome_som = re.sub(r"\s*\(.*?\)", "", som[0]).strip()
            if not cmds.confirmar(ctx or cmds.Contexto(), f"Você quis dizer {nome_som}?"):
                return "Ok, não abri."
            liberar()
            abrir_app(som[1])
            return f"Abrindo {nome_som}."
    except Cancelado:
        return "Ok, não abri."
    # vários pedidos numa frase ("abre o Spotify e coloca o volume em 30"): quem interpreta é a IA do catálogo,
    # em vez de dizer que não achou um programa chamado "spotify e coloca o volume em 30"
    if re.search(r" e (?:o |a )?(?:coloca|bota|pesquisa|abre|aumenta|abaixa|toca|muda|fecha|minimiza|maximiza|pausa|volume|"
                 r"tela cheia)\b", bruto):
        return None
    # não é programa nem site: talvez seja uma pasta do computador (índice de jarvis_pastas): "abre os backups", "abre o hd 2"
    if verbo_abrir and len(bruto.split()) <= 4:
        try:
            achou = jarvis_pastas.abrir_do_indice(bruto, True, ctx or cmds.Contexto())
        except Exception:  # noqa: BLE001
            achou = None
        if achou is not None:
            return achou
    # "liga a luz", "roda o teste": não é pedido para abrir programa; deixa o modelo responder
    return f"Não encontrei {bruto} no seu computador." if verbo_abrir else None


def interpretar(texto: str, ctx: "cmds.Contexto | None" = None) -> str | None:
    """Comando de voz -> o que falar ("" = nada); None = é conversa, vai para o modelo.
    Pedido curto de ação que nenhum comando entendeu ("minimiza o negócio") NÃO vai para o modelo:
    ele inventava "já minimizei" sem ter feito nada."""
    feito = tentar_comando(texto, ctx)
    if feito is None and IA_INTERPRETA and ctx is not None:
        # nenhuma regra entendeu: o modelo local traduz o pedido em comandos do catálogo e eu os executo
        feito = jarvis_ia.interpretar_com_ia(texto, ctx, lambda c: tentar_comando(c, ctx), info)
    if feito is None and cmds.parece_pedido_de_acao(cmds.Fala(texto)):
        return cmds.MSG_NAO_ENTENDI_ACAO
    return feito


def ligar_motor(jarvis, bandeja: Bandeja) -> None:
    """Conecta no Ollama; se ele não estiver rodando, tenta abrir e espera."""
    tentou_abrir = False
    inicio = time.time()
    while True:
        try:
            jarvis._ensure_engine()  # noqa: SLF001
            return
        except Exception as exc:
            if time.time() - inicio > 300:
                raise RuntimeError(f"Ollama não respondeu em 5 minutos: {exc}") from exc
            bandeja.set("aguardando Ollama")
            if not tentou_abrir:
                tentou_abrir = True
                exe = shutil.which("ollama") or str(
                    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe")
                if Path(exe).exists():
                    info("Ollama parado; iniciando 'ollama serve'...")
                    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    subprocess.Popen([exe, "serve"], creationflags=flags,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(5)


# ------------------------------------------------------------------ main
def main() -> int:
    modo_bandeja = "--bandeja" in sys.argv
    PASTA.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("PYTHONUTF8", "1")

    if "--spotify" in sys.argv:  # setup único do Spotify (antes do mutex)
        try:
            sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except Exception:
            pass
        # jarvis-escuta --spotify [CLIENT_ID]: com o id no comando não precisa digitar nada
        resto = [a for a in sys.argv[1:] if not a.startswith("--")]
        return cmds.configurar_spotify(resto[0] if resto else None)

    if modo_bandeja:
        log = open(ARQUIVO_LOG, "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log
        print(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} Jarvis iniciado =====", flush=True)
    else:
        try:
            sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except Exception:
            pass

    if not instancia_unica():
        info("O Jarvis já está rodando (veja o ícone perto do relógio).")
        return 0

    bandeja = Bandeja(modo_bandeja)
    bandeja.hud = jarvis_hud.Hud(os.environ.get("JARVIS_HUD", "1") != "0")

    from rich.console import Console

    from openjarvis import Jarvis
    from openjarvis.cli._voice_chat import VoiceSession, _terminal_safe_text, speak
    from openjarvis.core.types import Message, Role
    from openjarvis.speech.voice_io import play_wav, record_until_silence

    console = Console(file=sys.stdout, force_terminal=not modo_bandeja,
                      no_color=modo_bandeja, width=120)
    try:
        info("Carregando o OpenJarvis (modelo, voz e ouvido)...")
        jarvis = Jarvis()
        cfg = jarvis.config
        sessao = VoiceSession(cfg)
        stt = sessao.get_stt_backend()
        if stt is None:
            raise RuntimeError("reconhecimento de voz indisponível")
        if sessao.get_tts_backend() is None:
            raise RuntimeError("voz (Kokoro) indisponível")
        idioma = sessao.get_stt_language()
        transcritor = jarvis_stt.Transcritor(
            prompt=VOCABULARIO_STT, modelo=STT_MODELO, device=STT_DEVICE,
            jogo_aberto=jarvis_hud.jogo_aberto, arquivo_log=ARQUIVO_JARVIS_LOG, info=info)
        try:
            transcritor.carregar()  # uma vez só, aqui; os comandos reaproveitam o modelo
        except Exception as exc:
            info(f"faster-whisper próprio indisponível ({exc}); usando o reconhecimento do OpenJarvis.")
            transcritor = None
            ajustar_vocabulario(stt)
        modelo_ia = cfg.intelligence.default_model
        ligar_motor(jarvis, bandeja)
        motor = jarvis._engine  # noqa: SLF001
        wakeword = carregar_wakeword()
        voz_kokoro = carregar_voz_nova()
        info(f"{len(apps_instalados())} programas do Menu Iniciar disponíveis por voz.")
        # um app do Menu Iniciar com o mesmo nome tem prioridade sobre um jogo parecido
        cmds.jarvis_otimizar.APP_EXISTE = lambda alvo: _norm(alvo) in apps_instalados()
    except Exception as exc:
        info(f"ERRO ao iniciar: {exc}")
        bandeja.set("erro (veja o log)")
        if modo_bandeja:
            time.sleep(3600)  # mantém o ícone vermelho para o usuário ver
        return 1

    sistema_base = cfg.agent.default_system_prompt or "Responda sempre em português do Brasil."
    sistema_voz = (" Você é o J.A.R.V.I.S. de Tony Stark: educado, elegante, direto e leal, com humor seco e levemente "
                   "sarcástico quando combinar; trate o Gian por \"senhor\" de vez em quando, sem exagero. "
                   "Você está numa conversa por voz: responda em no máximo três "
                   "frases curtas, sem markdown, listas ou emojis. Não termine com pergunta, a menos "
                   "que precise mesmo de uma resposta. Nesta conversa você NÃO controla o computador: só os "
                   "comandos de voz reconhecidos fazem ações. Nunca diga que minimizou, abriu, fechou, "
                   "ligou ou executou algo; se o pedido era uma ação, diga que não entendeu o comando. "
                   "Você também executa comandos "
                   "de voz no PC (Spotify, volume, lembretes, clima, pastas, status do computador, "
                   "limpeza, notas e mais); se perguntarem o que você faz, diga para pedirem "
                   "\"o que você sabe fazer\".")
    sistema = sistema_base + sistema_voz
    historico: list = []

    def falar_kokoro_onnx(texto: str) -> bool:
        """Voz nova, com a voz e a velocidade do config_voz.json (lidas a cada fala).
        False = Kokoro ONNX indisponível; quem chama usa a voz do OpenJarvis."""
        if voz_kokoro is None:
            return False
        if not texto.strip():
            return True
        amostras, sr = voz_kokoro.gerar(texto)
        try:
            bandeja.hud.falando(jarvis_hud.envelope_amostras(amostras, sr))
        except Exception:
            pass
        tocar_amostras(amostras, sr)
        return True

    def falar_com_efeito(texto: str) -> bool:
        """Voz do OpenJarvis (reserva), mandando o volume para o pop-up animado."""
        backend = sessao.get_tts_backend()
        if backend is None:
            return False
        voice_id, speed = sessao.voice_for_backend(backend, console)
        kw = {"output_format": "wav", "speed": speed}
        if voice_id:
            kw["voice_id"] = voice_id
        resultado = backend.synthesize(texto, **kw)
        if not resultado.audio:
            return True
        try:
            bandeja.hud.falando(jarvis_hud.envelope(resultado.audio))
        except Exception:
            pass
        play_wav(resultado.audio, sample_rate=resultado.sample_rate)
        return True

    def falar(texto: str) -> None:
        with FALA_LOCK:  # lembretes falam de outra thread
            bandeja.set("falando")
            try:
                if falar_kokoro_onnx(texto):
                    return
            except Exception as exc:
                console.print(f"Kokoro ONNX falhou ({_terminal_safe_text(exc)}); usando a voz do OpenJarvis.")
            try:
                if falar_com_efeito(texto):
                    return
            except Exception as exc:
                console.print(f"Voz com efeito falhou ({_terminal_safe_text(exc)}); usando a voz normal.")
            speak(texto, console, sessao)

    def testar_voz() -> None:
        try:
            from vozes import config_voz

            nome = config_voz.nome_da_voz()
        except ImportError:
            nome = "atual"
        threading.Thread(target=falar, args=(f"Olá, eu sou o Jarvis. Esta é a voz {nome}.",),
                         daemon=True).start()

    bandeja.testar_voz = testar_voz

    def transcrever_audio(audio: bytes) -> str:
        return transcrever_com_reserva(
            transcritor, stt, audio, idioma, lambda m: console.print(_terminal_safe_text(m)))

    def transcrever_chamada(audio: bytes) -> str:
        """Fala que talvez seja "Jarvis": NÃO vai para o jarvis_log.txt (só a chamada de verdade é registrada)."""
        return transcrever_com_reserva(transcritor, stt, audio, idioma, lambda m: None, registrar=False,
                                       extra={"prompt": jarvis_chamada.PROMPT_CHAMADA})

    def registrar_chamada(texto: str) -> None:
        if transcritor is not None:
            transcritor.registrar(texto, 0.0)

    def confirmar_chamada(audio) -> bool:
        """O Whisper ouve o trecho em que o detector achou "Hey Jarvis" e diz se tem mesmo o nome (texto descartado)."""
        texto = transcrever_chamada(jarvis_chamada.wav_bytes(audio))
        valeu = jarvis_chamada.contem_jarvis(texto)
        depurar_chamada({"tipo": "texto", "texto": texto, "acordou": valeu})
        return valeu

    def aguardar_chamada() -> str:
        """Espera ser chamado. Devolve o que foi dito DEPOIS do nome na mesma frase ("" = só o nome)."""
        if chamado_durante_a_fala():   # cortou a fala dizendo "Hey Jarvis": já vale como chamada
            return ""
        if MODO_ATIVACAO == "voz":
            bandeja.hud.modo = "voz"   # indicador na tela: J
            resto = jarvis_chamada.esperar(
                transcrever_chamada, jogo_aberto=jarvis_hud.jogo_aberto, pausado=pausado_agora,
                ganho=lambda: GANHO, ao_acordar=registrar_chamada, info=info, sinal=bandeja.hud.sinal,
                depurar=depurar_chamada)
            if resto is not None:
                return resto
            info("Jogo aberto: a escuta por voz parou; uso o detector \"Hey Jarvis\" enquanto durar a partida.")
        bandeja.hud.modo = "detector"   # indicador na tela: H (aqui é preciso dizer "Hey Jarvis")
        esperar_hey_jarvis(wakeword, confirmar_chamada)
        return ""

    def ouvir() -> str:
        """Grava e transcreve (usado nas confirmações por voz)."""
        bandeja.set("ouvindo")
        try:
            audio = record_until_silence()
            return transcrever_audio(audio)
        except Exception as exc:
            console.print(f"Erro ao ouvir: {_terminal_safe_text(exc)}")
            return ""

    def llm(instrucao: str, pergunta: str, longo: bool = False, temperatura: float | None = None,
            max_tokens: int | None = None) -> str:
        """Pergunta ao modelo com a data/hora de agora no prompt."""
        bandeja.set("pensando")
        base = sistema_base + ("" if longo else sistema_voz)
        msgs = [Message(role=Role.SYSTEM, content=f"{base} {cmds.data_hora_prompt()} {instrucao}".strip()),
                Message(role=Role.USER, content=pergunta)]
        limite = cfg.intelligence.max_tokens
        r = gerar_com_prazo(motor, msgs, modelo_ia,
                            cfg.intelligence.temperature if temperatura is None else temperatura,
                            max_tokens or (max(limite, 1024) if longo else limite),
                            TIMEOUT_CONVERSA if longo else TIMEOUT_MODELO_CURTO)
        return (r.get("content") or "").strip()

    def notificar(titulo: str, msg: str) -> None:
        if bandeja.icone is not None:
            try:
                bandeja.icone.notify(msg, titulo)
            except Exception:
                pass

    ctx = cmds.Contexto(falar=falar, ouvir=ouvir, llm=llm, bip=bip, notificar=notificar)
    cmds.iniciar(ctx)

    def log_agente(msg: str) -> None:
        info(msg)
        jarvis_agente.anotar(ARQUIVO_JARVIS_LOG, msg)

    # agente com ferramentas (nanobot): responde a conversa e junta várias ações; carrega em segundo plano
    agente = jarvis_agente.Agente(
        executar=lambda c: jarvis_agente.executar_comando(c, ctx, lambda x: tentar_comando(x, ctx), log_agente, agente.fala_atual),
        pesquisar=lambda p: jarvis_agente.pesquisar_na_web(p, ctx, log_agente),
        jogo_aberto=jarvis_hud.jogo_aberto, log=log_agente)
    bandeja.agente = agente
    jarvis_extras.GANCHO_AGENTE["sensibilidade"] = mudar_sensibilidade
    jarvis_extras.GANCHO_AGENTE["definir"] = agente.definir_modo
    jarvis_extras.GANCHO_AGENTE["ler"] = lambda: (
        f"O agente está em modo {jarvis_agente.NOMES_MODO[agente.modo]}."
        + ("" if agente.nuvem else " Não há chave da nuvem configurada."))
    if agente.ligado:
        threading.Thread(target=agente.iniciar, name="agente-partida", daemon=True).start()

    console.print("\nPronto! Diga " + ("\"Jarvis\" (ou \"Jarvis, abre o chrome\" de uma vez). " if MODO_ATIVACAO == "voz"
                                  else "\"Hey Jarvis\" (pronúncia em inglês: rêi djárvis). ")
                  + ("Use o ícone perto do relógio para pausar ou sair.\n" if modo_bandeja
                     else "Ctrl+C para sair.\n"))
    falar("Pronto. É só me chamar.")

    seguir = False
    chamadas_no_meio = 0
    seguidas = 0  # retomadas sem "Hey Jarvis" desde a última vez que me chamaram
    while True:
        try:
            direto = ""
            if not seguir:
                seguidas = 0
                bandeja.set("pausado" if PAUSADO.is_set() else "aguardando")
                console.print("Aguardando \"Jarvis\"..." if MODO_ATIVACAO == "voz" else "Aguardando \"Hey Jarvis\"...")
                direto = aguardar_chamada()
                bip_ouvindo()
            else:
                seguidas += 1
            bandeja.set("ouvindo")
            console.print("Ouvindo... (fale agora)" if not seguir else
                          f"Ouvindo a continuação ({seguidas}/{MAX_SEGUIDAS})...")
            t_inicio = time.time()
            if direto:   # "Jarvis, abre o chrome" dito de uma vez: o comando já veio junto com o nome
                texto, t_gravou = direto, time.time()
            else:
                audio = (record_until_silence(silence_seconds=PAUSA_FIM_FALA, startup_silence_seconds=ESPERA_SEGUIDA) if seguir
                         else record_until_silence(silence_seconds=PAUSA_FIM_FALA))
                t_gravou = time.time()
                try:
                    texto = transcrever_audio(audio)
                except Exception as exc:
                    console.print(f"Erro ao transcrever: {_terminal_safe_text(exc)}")
                    texto = ""
            t_transcreveu = time.time()
            if len(texto) < 2:
                if not seguir:
                    bip(440)
                seguir = False
                continue

            console.print(f"Você: {_terminal_safe_text(texto)}")
            if eh_so_chamada(texto) and chamadas_no_meio < 3:
                # disse "Hey Jarvis" durante a continuação: é uma chamada, não uma pergunta ao modelo
                chamadas_no_meio += 1
                bip_ouvindo()
                console.print("Chamado no meio da conversa: pode falar o comando.")
                seguir, seguidas = True, max(0, seguidas - 1)
                continue
            chamadas_no_meio = 0
            if quer_sair(texto):
                if modo_bandeja:
                    PAUSADO.set()
                    falar("Ok, pausei. Para voltar, use o ícone perto do relógio.")
                    seguir = False
                    continue
                falar("Até mais!")
                return 0

            try:
                feito = interpretar(texto, ctx)
            except Exception as exc:
                feito = f"Não consegui fazer isso: {exc}"
            if feito is not None:
                console.print(f"Jarvis (comando): {_terminal_safe_text(feito) or '(feito, sem fala)'}\n")
                if feito:
                    falar(feito)
                else:
                    bip(660, 0.08)  # comando silencioso (minimizar, volume...): sinal de que foi feito
                console.print(f"⏱ gravação {t_gravou - t_inicio:.1f}s | transcrição {t_transcreveu - t_gravou:.1f}s "
                              f"| ação e fala {time.time() - t_transcreveu:.1f}s")
                # ação feita: ouve mais um pedido sem "Hey Jarvis" (limitado a MAX_SEGUIDAS), depois volta a aguardar
                seguir = pode_seguir(seguidas)
                if seguir:
                    console.print("Pode falar o próximo comando (ou aguarde: volto para o \"Hey Jarvis\").")
                continue

            bandeja.set("pensando")
            resposta = None
            if agente.disponivel():
                # etapa 3: o nanobot conversa e usa as ferramentas; qualquer falha cai na conversa simples abaixo
                try:
                    r_agente = agente.perguntar(texto)
                    resposta = r_agente.texto
                    log_agente(jarvis_agente.linha_de_log(r_agente))
                except Exception as exc:
                    log_agente(f"Agente: falhou ({type(exc).__name__}: {_terminal_safe_text(exc)}); uso a conversa simples.")
            if resposta is None:
                mensagens = [Message(role=Role.SYSTEM, content=f"{sistema} {cmds.data_hora_prompt()}"), *historico,
                             Message(role=Role.USER, content=texto)]
                try:
                    resultado = gerar_com_prazo(motor, mensagens, modelo_ia, cfg.intelligence.temperature,
                                                cfg.intelligence.max_tokens, TIMEOUT_CONVERSA)
                    resposta = (resultado.get("content") or "").strip()
                except Exception as exc:
                    console.print(f"Erro no modelo: {_terminal_safe_text(exc)}")
                    falar("Desculpe, tive um problema para responder.")
                    seguir = False
                    continue

            resposta = re.sub(r"<think>.*?</think>", "", resposta, flags=re.S).strip()
            console.print(f"Jarvis: {_terminal_safe_text(resposta)}\n")
            historico += [Message(role=Role.USER, content=texto),
                          Message(role=Role.ASSISTANT, content=resposta)]
            historico = historico[-2 * MAX_TURNOS_HISTORICO:]
            falar(limpar_para_fala(resposta) or "Não sei responder isso.")
            seguir = pode_seguir(seguidas)
        except KeyboardInterrupt:
            raise
        except Exception as exc:  # microfone desconectado etc.: não morre
            console.print(f"Erro: {_terminal_safe_text(exc)}")
            bandeja.set("erro (tentando de novo)")
            seguir = False
            time.sleep(5)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nAté mais!")
        sys.exit(0)
