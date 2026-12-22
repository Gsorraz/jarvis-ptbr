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
import jarvis_aprender
import jarvis_chamada
import jarvis_comandos as cmds
import jarvis_extras
import jarvis_hud
import jarvis_ia
import jarvis_instancia
import jarvis_menu
import jarvis_par
import jarvis_base
import jarvis_pastas
import jarvis_remoto
import jarvis_stt
import jarvis_traces

# ------------------------------------------------- reconhecimento de fala (EDITE AQUI)
# Dica de vocabulário para o Whisper (initial_prompt): nomes de programas e termos que ele erra.
# Acrescente o que você costuma falar; mantenha curto (o Whisper só lê ~200 palavras).
VOCABULARIO_STT = ("Comandos para o Jarvis em português: abrir Chrome, Spotify, Manager Gold, TomTicket, "
                   "Power BI, Supabase, Word, Excel, PowerPoint, Outlook, Discord, Steam, WhatsApp, YouTube, "
                   "Gmail, Helldivers, Rainbow Six, VS Code, desligar, pesquisar.")
TIMEOUT_CONVERSA = float(os.environ.get("JARVIS_TIMEOUT_MODELO", "90"))  # s esperando o modelo (textos longos, conversa)
TIMEOUT_MODELO_CURTO = 30.0  # s esperando o modelo em tarefas curtas (resumir, pesquisar, traduzir)
IA_INTERPRETA = os.environ.get("JARVIS_IA", "1") != "0"  # pedidos soltos: o modelo local traduz em comandos
def _modelo_stt_padrao() -> str:
    """large-v3 COMPLETO (mais exato que o turbo) se já estiver baixado; senão o turbo. Nunca baixa 3 GB na partida do Jarvis."""
    try:
        base = Path.home() / ".cache" / "huggingface" / "hub" / "models--Systran--faster-whisper-large-v3" / "snapshots"
        if any((s / "model.bin").is_file() and (s / "model.bin").stat().st_size > 2_000_000_000 for s in base.iterdir()):
            return "large-v3"
    except OSError:
        pass
    return "large-v3-turbo"


STT_MODELO = os.environ.get("JARVIS_STT_MODELO") or _modelo_stt_padrao()  # JARVIS_STT_MODELO=large-v3-turbo volta ao modelo menor
STT_DEVICE = os.environ.get("JARVIS_STT_DEVICE", "auto")  # auto | cuda | cpu
# jarvis_log.txt: data/hora, tempo da transcrição, modelo e texto (fica ao lado deste arquivo)
ARQUIVO_JARVIS_LOG = Path(os.environ.get("JARVIS_LOG") or Path(__file__).resolve().parent / "jarvis_log.txt")

# ------------------------------------------------------------------ ajustes
LIMIAR = float(os.environ.get("JARVIS_LIMIAR", "0.4"))  # 0-1; maior = mais exigente. O nível de sensibilidade (abaixo) o troca na partida
PAUSA_FIM_FALA = float(os.environ.get("JARVIS_PAUSA_FIM", "1.2"))  # s de silêncio para dar a fala por encerrada (era 1,5)
CONVERSA_SEGUIDA = os.environ.get("JARVIS_SEGUIDA", "1") != "0"  # ouve de novo sem "Hey Jarvis"
MAX_SEGUIDAS = int(os.environ.get("JARVIS_MAX_SEGUIDAS", "2"))  # quantas retomadas seguidas, no máximo
ESPERA_SEGUIDA = 3.0  # segundos esperando a fala numa retomada
ESPERA_PRIMEIRA = float(os.environ.get("JARVIS_ESPERA_PRIMEIRA", "5.0"))  # s esperando você começar a falar depois de "Jarvis" (19/11: voltou a 5; com o gravador adaptativo só vale quando você não diz nada)
VOZ_EM_JOGO = os.environ.get("JARVIS_VOZ_EM_JOGO", "1") != "0"  # com jogo aberto continua ouvindo "Jarvis" (leve); 0 = volta ao detector "Hey Jarvis" em jogo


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
# 09/11: "maxima" baixou de 0,27 para 0,22: 72 chamadas ficaram entre 0,20 e 0,26 ("mas fraco") e o Gian precisava chamar várias vezes
NIVEIS_SENSIBILIDADE = {"normal": (0.40, 1.0), "alta": (0.33, 2.0), "maxima": (0.22, 3.0)}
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


def quer_fechar_tudo(texto: str) -> bool:
    """"Fecha tudo" / "encerra tudo" / "fecha o Jarvis e o Ollama": fecha o Jarvis E o Ollama (jogo pesado). Frases exatas: "fecha o navegador" etc.
    continuam sendo comandos do PC. ("tchau"/"pode parar" só pausam.)"""
    n = cmds.norm(texto)
    n = re.sub(r"^(?:jarvis |por favor )+", "", n)
    n = re.sub(r"(?: por favor)+$", "", n).strip()
    n = n.removesuffix(" jarvis") if n not in ("fecha o jarvis", "fechar o jarvis", "encerra o jarvis", "feche o jarvis") else n   # "fecha tudo, Jarvis"
    return n in ("fecha tudo", "fechar tudo", "encerra tudo", "encerrar tudo", "fecha tudo agora", "fecha o jarvis e o ollama", "fechar o jarvis e o ollama",
                 "fecha o jarvis e o lhama", "fecha jarvis e ollama", "encerra o jarvis e o ollama", "encerrar o jarvis e o ollama",
                 "fecha o jarvis", "fechar o jarvis", "encerra o jarvis", "feche o jarvis", "feche tudo")


def info(msg: str) -> None:
    print(msg, flush=True)


# ------------------------------------------------------------- bandeja
PRAZO_SAIR_S = 12.0   # "Sair"/"fecha tudo": passado este tempo o Jarvis fecha mesmo que o Ollama ainda não tenha terminado de fechar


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
            pystray.MenuItem("Modo jogo (libera a placa de vídeo)", self._alternar_modo_jogo,
                             checked=lambda _i: bool(jarvis_hud.MODO_JOGO["ligado"])),
            *self._itens_voz(),
            # 21/12: menu CURTO (cabe sempre na tela, "Sair" sempre visível); o resto fica em "Mais opções"
            pystray.MenuItem("Mais opções", pystray.Menu(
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
                pystray.MenuItem("Celular (acesso pela rede, com código)", self._alternar_celular,
                                 checked=lambda _i: jarvis_remoto.ligado()),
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
            )),
            pystray.MenuItem("Abrir log", self._abrir_log),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Sair (fecha o Jarvis e o Ollama)" if jarvis_par.ativo() else "Sair", self._sair),
        )
        self.icone = jarvis_menu.criar_icone(pystray, "jarvis_escuta", self._imagem("carregando"), "Jarvis: carregando...", menu,
                                                registrar=info, acao_sair=self._sair)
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
        try:
            jarvis_remoto.definir_estado(estado)   # o orbe do app no celular segue o mesmo estado do indicador do PC
        except Exception:  # noqa: BLE001
            pass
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

    def _alternar_modo_jogo(self, _icone, _item) -> None:
        """Item "Modo jogo" do menu: o mesmo que dizer "Jarvis, modo jogo" / "modo normal"."""
        try:
            ligado = cmds.ligar_modo_jogo(not jarvis_hud.MODO_JOGO["ligado"])
            info("Modo jogo ligado pelo menu: liberando a placa de vídeo; me chame com Hey Jarvis." if ligado
                 else "Modo normal (pelo menu): trazendo o modelo e a transcrição de volta para a placa de vídeo.")
            if self.icone is not None:
                self.icone.update_menu()
        except Exception as exc:  # noqa: BLE001
            info(f"Modo jogo: não consegui alternar pelo menu ({type(exc).__name__}: {exc}).")

    def _alternar_agente(self, _icone, _item) -> None:
        if self.agente is not None:
            info("Agente com ferramentas: " + ("ligado" if self.agente.alternar() else "desligado (conversa simples)"))

    def _alternar_celular(self, _icone, _item) -> None:
        if jarvis_remoto.ligado():
            jarvis_remoto.desligar()
            info("Acesso pelo celular: desligado.")
            return
        erro = jarvis_remoto.ligar(getattr(self, "ctx_pc", None) or cmds.Contexto())
        info(erro or f"Acesso pelo celular: ligado. Peça \"Jarvis, mostra o código do celular\" para ver o endereço e o código.")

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
        """Ícone > Sair (e "Jarvis, fecha tudo", e o Ollama fechado): fecha o Jarvis E o Ollama (JARVIS_PAR_OLLAMA=0 deixa o Ollama aberto)."""
        # Relógio de segurança: fechar o Ollama não pode segurar o Jarvis (jogo pesado: o Gian quer tudo fechado). Passou do prazo, sai assim mesmo.
        relogio = threading.Timer(PRAZO_SAIR_S, os._exit, (0,))
        relogio.daemon = True
        relogio.start()
        jarvis_par.marcar_encerrando()   # o vigia do Ollama e o reinício por GPU não reabrem o Ollama que vai ser fechado agora
        try:   # 22/12: o log não dizia por que o Jarvis fechou (9 sessões curtas sem motivo)
            info(f"Encerrando: Sair ({'menu do ícone' if _item is not None else threading.current_thread().name}).")
        except Exception:  # noqa: BLE001
            pass
        try:   # 22/12: o servidor do Chatterbox (GPU) ficava aberto depois do Sair
            _cb = sys.modules.get("vozes.voz_chatterbox")
            if _cb is not None and _cb.ativado():
                _cb.desligar_servidor()
        except Exception:  # noqa: BLE001
            pass
        try:
            if jarvis_par.ativo():
                jarvis_par.encerrar_ollama(info)
        except Exception as exc:  # noqa: BLE001 (nunca impede o Jarvis de fechar)
            info(f"Não consegui fechar o Ollama: {type(exc).__name__}: {exc}")
        try:
            jarvis_instancia.apagar()   # o os._exit abaixo pula o atexit: sem isto o Jarvis fechado ficava "travado" no arquivo de instância
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.icone is not None:
                self.icone.stop()
        finally:
            os._exit(0)


def instancia_unica(nome: str = "Global\\JarvisEscutaOpenJarvis") -> bool:
    """Impede dois Jarvis disputando o microfone."""
    if os.name != "nt":
        return True
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    ctypes.set_last_error(0)   # (o Windows não zera o erro quando cria um mutex novo: um 183 antigo daria falso "já existe")
    h = k32.CreateMutexW(None, False, nome)
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        if h:
            k32.CloseHandle(h)   # 30/11: o handle do mutex JÁ EXISTENTE mantinha o mutex vivo mesmo depois de o Jarvis antigo ser encerrado
        return False
    return True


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


_VIGIA_FALA_TRAVA = threading.Lock()   # 22/12: um vigia por vez (pedaços seguidos abriam outro antes do anterior fechar o microfone)


def _vigia_da_fala(fim: threading.Event) -> None:
    if not _VIGIA_FALA_TRAVA.acquire(timeout=1.0):   # o vigia do pedaço anterior ainda não soltou o modelo/microfone: este pedaço vai sem
        return
    try:
        if _WAKE_FALA["modelo"] is None:
            _WAKE_FALA["modelo"] = carregar_wakeword()   # segundo modelo: o da escuta principal não é compartilhado
        vigiar_interrupcao(_WAKE_FALA["modelo"], fim)
    except Exception as exc:  # noqa: BLE001 (sem microfone/modelo: a fala toca normalmente)
        if not _WAKE_FALA["falhou"]:
            _WAKE_FALA["falhou"] = True
            info(f"Interromper a fala por voz indisponível: {exc}")
    finally:
        _VIGIA_FALA_TRAVA.release()


LIMITE_PEDACO_FALA = 320   # caracteres por pedaço sintetizado em textos longos


def falar_em_pedacos(texto: str, gerar, tocar, parar: threading.Event, mostrar=lambda amostras, sr: None) -> int:
    """Fala um texto LONGO inteiro sem esperar a síntese de tudo: enquanto toca um pedaço, sintetiza o seguinte. Um 'Hey Jarvis' (parar)
    corta o resto. Devolve quantos pedaços tocou. Se a síntese falhar no meio, para ali (nada de repetir o texto desde o começo)."""
    from concurrent.futures import ThreadPoolExecutor

    pedacos = cmds.partir_leitura(texto, LIMITE_PEDACO_FALA)
    tocados = 0
    if not pedacos:
        return 0
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sintese")
    try:
        futuro = pool.submit(gerar, pedacos[0])
        for i in range(len(pedacos)):
            try:
                amostras, sr = futuro.result()
            except Exception:
                if tocados == 0:
                    raise
                info("Voz: a síntese falhou no meio do texto; parei de ler aqui.")
                break
            if parar.is_set():   # 22/12: pedido de parar enquanto sintetizava este pedaço
                break
            if i + 1 < len(pedacos):
                futuro = pool.submit(gerar, pedacos[i + 1])
            mostrar(amostras, sr)
            tocar(amostras, sr)
            tocados += 1
            if parar.is_set():
                break
    finally:
        pool.shutdown(wait=False, cancel_futures=True)   # corte por "Hey Jarvis": não espera a síntese do pedaço seguinte
    return tocados


def tocar_amostras(amostras, sr: int, limpar: bool = True) -> None:
    """Toca e espera acabar, com limite de tempo (sd.wait() puro trava se o dispositivo de áudio sumir).
    Falas longas: uma thread ouve o microfone e um 'Hey Jarvis' (ou PARAR_FALA) corta o áudio.
    limpar=False (22/12, leitura em pedaços): NÃO zera um "para" pedido entre um pedaço e outro (antes o pedaço seguinte o apagava)."""
    if limpar:
        PARAR_FALA.clear()
    elif PARAR_FALA.is_set():
        return
    vigia_fim = threading.Event()
    if (len(amostras) / sr > 2.0 and os.environ.get("JARVIS_INTERROMPER", "1") != "0"
            and not _WAKE_FALA["falhou"] and not pausado_agora()):
        threading.Thread(target=_vigia_da_fala, args=(vigia_fim,), daemon=True).start()
    sd.play(amostras, sr)
    fim = time.time() + len(amostras) / sr + 3.0
    try:
        while time.time() < fim and sd.get_stream().active and not PARAR_FALA.is_set():
            jarvis_instancia.sinal_de_vida()
            time.sleep(0.05)
    except Exception:  # sem stream ativo = já terminou
        pass
    vigia_fim.set()
    sd.stop()


def carregar_voz_nova():
    """Chatterbox PT-BR (vozes/voz_chatterbox.py, servidor local na GPU) se o config_voz.json tiver
    "motor": "chatterbox" e ele estiver instalado (chatterbox/instalar-chatterbox.ps1); ele usa o
    Kokoro de reserva sozinho. Senão Kokoro ONNX (vozes/voz_kokoro.py), carregado UMA vez no início.
    Devolve o módulo, ou None se faltar o pacote ou o modelo (fica a voz do OpenJarvis)."""
    try:
        from vozes import voz_chatterbox

        if voz_chatterbox.disponivel():
            inicio = time.time()
            if voz_chatterbox.aquecer():
                info(f"Voz Chatterbox PT-BR pronta em {time.time() - inicio:.1f}s (voz {voz_chatterbox.voz_atual()}).")
            else:
                info(f"Chatterbox ainda não respondeu ({voz_chatterbox.ultimo_erro() or 'carregando'}); "
                     "o Kokoro fala até ele ficar pronto.")
            return voz_chatterbox
    except Exception as exc:
        info(f"Chatterbox falhou ao carregar ({exc}); usando o Kokoro ONNX.")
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
                bloco = fila.get(timeout=5)
                parados = 0
                jarvis_instancia.sinal_de_vida()
            except queue.Empty:  # o microfone parou de entregar áudio
                parados += 1
                info("Aviso: o microfone não está entregando áudio (desconectado ou em uso por outro programa?).")
                if parados >= 2:  # 10 s sem áudio (era 30 s; 29/11 o Jarvis ficou surdo meio minuto): sai para o laço principal reabrir o microfone
                    raise RuntimeError("microfone sem áudio por 10 s; reabrindo")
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
                # 14/11: com jogo aberto a conferência vale SEMPRE (uma fala do jogo deu nota 0,43 e foi tratada como comando)
                if confirmar is not None and (nota < NOTA_SEGURA or _jogo_agora()):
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
def tocar_wav_com_prazo(tocar, dados: bytes, sample_rate: int, prazo: float) -> bool:
    """22/12: play_wav do OpenJarvis termina em sd.wait() SEM prazo; se o fone/headset some no meio, a thread fica parada para sempre
    SEGURANDO o FALA_LOCK (e o Jarvis inteiro emudece). Toca numa thread auxiliar e espera no máximo `prazo` s; estourou = sd.stop()
    (destrava o sd.wait) e segue. Devolve False se estourou."""
    erro: list = []

    def _tocar() -> None:
        try:
            tocar(dados, sample_rate=sample_rate)
        except Exception as exc:  # noqa: BLE001
            erro.append(exc)

    t = threading.Thread(target=_tocar, name="som", daemon=True)
    t.start()
    t.join(prazo)
    if t.is_alive():
        try:
            sd.stop()
        except Exception:  # noqa: BLE001
            pass
        info(f"Áudio: o som não terminou em {prazo:.0f} s (dispositivo de saída sumiu?); segui sem esperar.")
        return False
    if erro:
        raise erro[0]
    return True


def _duracao_wav(dados: bytes, sample_rate: int) -> float:
    try:
        with wave.open(io.BytesIO(dados), "rb") as w:
            return w.getnframes() / float(w.getframerate() or sample_rate)
    except Exception:  # noqa: BLE001 (não é WAV: estima por int16 mono)
        return len(dados) / (2.0 * max(1, sample_rate))


# 22/12 (revisão de segurança): o celular fala com o PC por HTTP na rede local; quem pegasse o token (mesma Wi-Fi) podia abrir o PowerShell,
# mandar "digita <comando>" e "aperta enter" = executar qualquer coisa no PC. Estes pedidos agora só valem pela voz, no PC.
# JARVIS_REMOTO_TUDO=1 volta ao comportamento antigo.
_RE_REMOTO_BLOQUEADO = re.compile(
    r"^(?:(?:hey |ei |oi )?jarvis,? )?(?:por favor,? )?(?:"
    r"digit\w*|escrev\w* (?:aqui|ai|no|na|isso)|col[ae]r?\b|cola\b|aperta\w*|aperte|pression\w*|tecl\w*|"
    r"(?:deslig|reinici|suspend|hibern|bloque|encerr)\w*(?: (?:o|a))? (?:pc|computador|notebook|maquina|windows|sistema|tela)|"
    r"(?:agend|program)\w* (?:o |um )?(?:desligamento|reinicio)|"
    r"execut\w*(?: (?:o|um))? (?:comando|script|atalho)|rod[ae]r?(?: (?:o|um))? (?:comando|script)|"
    r"(?:le|ler|leia|fala|diz|mostra|manda)(?: (?:pra|para) mim)?(?: o)?(?: que)?(?: eu)? (?:copiei|selecionei|esta copiado|esta selecionado)|"
    r".*area de transferencia)")


def pedido_remoto_bloqueado(texto: str) -> str:
    """Mensagem de recusa se o pedido do CELULAR controla teclado/energia/scripts/área de transferência; "" se pode."""
    if os.environ.get("JARVIS_REMOTO_TUDO", "0") == "1":
        return ""
    try:
        n = cmds.norm(texto or "")
    except Exception:  # noqa: BLE001
        return ""
    if _RE_REMOTO_BLOQUEADO.match(n):
        return "Por segurança, isso só pela voz, aqui no computador."
    return ""


def reiniciar_audio() -> bool:
    """Reinicia o PortAudio (relê os dispositivos). Sem isto, um headset religado só voltava reiniciando o Jarvis.
    Só com o FALA_LOCK livre (nenhuma fala/vigia de outra thread com stream aberto) e sem o vigia da fala ativo."""
    if not FALA_LOCK.acquire(timeout=3.0):
        info("Áudio: não reiniciei o PortAudio agora (uma fala está tocando).")
        return False
    try:
        if not _VIGIA_FALA_TRAVA.acquire(timeout=1.5):
            return False
        try:
            jarvis_chamada.fechar_sessao()
            try:
                sd.stop()
            except Exception:  # noqa: BLE001
                pass
            try:
                sd._terminate()  # noqa: SLF001
            except Exception as exc:  # noqa: BLE001
                info(f"Áudio: não consegui reiniciar o PortAudio ({type(exc).__name__}).")
                return False
            for _ in range(3):   # se a 1ª iniciação falhar, o PortAudio NÃO pode ficar desligado
                try:
                    sd._initialize()  # noqa: SLF001
                    info("Áudio: 3 erros seguidos; reiniciei o PortAudio (lista de microfones e fones relida).")
                    return True
                except Exception:  # noqa: BLE001
                    time.sleep(1.0)
            info("Áudio: o PortAudio não voltou depois de reiniciar; tento de novo no próximo erro.")
            return False
        finally:
            _VIGIA_FALA_TRAVA.release()
    finally:
        FALA_LOCK.release()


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
    tocar_wav_com_prazo(play_wav, _onda_bip([(freq, dur)]), 24000, dur + 3.0)


def bip_ouvindo() -> None:
    """"Estou ouvindo": duas notas subindo (0,3 s), mais fortes, com 0,18 s de silêncio antes. O bipe antigo (0,12 s) o headset
    USB do Gian engolia: o áudio dele só "acorda" depois de uns 0,2 s sem som, e as respostas faladas, longas, ele ouvia."""
    from openjarvis.speech.voice_io import play_wav

    with FALA_LOCK:
        tocar_wav_com_prazo(play_wav, _onda_bip([(784, 0.14), (1175, 0.16)], amp=0.5, lead=0.18), 24000, 4.0)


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


_VOCAB_CACHE: dict = {"ts": 0.0, "texto": ""}


def vocabulario_atual() -> str:
    """A dica do Whisper = a fixa + o que VOCÊ usa: programas que mais abriu (pelo log), apelidos que ensinou ("kromi" -> chrome) e atalhos de voz.
    Refeita a cada 10 min. Curta (o Whisper lê ~200 palavras)."""
    if time.time() - _VOCAB_CACHE["ts"] < 600 and _VOCAB_CACHE["texto"]:
        return _VOCAB_CACHE["texto"]
    extras: list = []
    try:
        cont: dict = {}
        for ln in ARQUIVO_LOG.read_text("utf-8", errors="replace").splitlines()[-4000:]:
            m = re.match(r"^Jarvis \(comando\): Abrindo (.+?)\.", ln)
            if m:
                for nome in re.split(r" e ", m.group(1)):
                    nome = re.sub(r"^(?:o |a )", "", nome.strip())
                    if 2 < len(nome) <= 30:
                        cont[nome] = cont.get(nome, 0) + 1
        extras += [n for n, _q in sorted(cont.items(), key=lambda kv: -kv[1])[:12]]
        extras += list(jarvis_extras.ler_correcoes().values())[:10]
        extras += [v["nome"] for v in jarvis_extras.carregar_comandos().values()][:8]
    except Exception:  # noqa: BLE001
        pass
    vistos, finais = set(_norm(VOCABULARIO_STT).split()), []
    for e in extras:
        k = _norm(e)
        if k and k not in vistos and k not in finais:
            finais.append(k if e.islower() else e)
    texto = VOCABULARIO_STT + (" Também: " + ", ".join(finais[:24]) + "." if finais else "")
    _VOCAB_CACHE.update(ts=time.time(), texto=texto[:900])
    return _VOCAB_CACHE["texto"]


# o Whisper pequeno (que fala com o jogo aberto) ouve "play no vídeo" como "plano vídeo" (log de 10/11: a frase foi para a nuvem e levou 19 s)
CORRECOES_PADRAO = {"plano vídeo": "play no vídeo", "plano video": "play no vídeo", "plei no vídeo": "play no vídeo", "plei no video": "play no vídeo",
                    "pleino vídeo": "play no vídeo", "pleino video": "play no vídeo",
                    "tela cheio": "tela cheia", "telacheia": "tela cheia", "tela cheira": "tela cheia"}   # só erros que não existem em frase normal ("la cheia"/"tela chega" corromperiam "a praia la cheia", "a tela chega a travar")


def corrigir_fala(texto: str) -> str:
    """Aplica as correções que você ENSINOU ("kromi" -> "chrome") em qualquer parte da fala, só palavra inteira."""
    try:
        correcoes = {**CORRECOES_PADRAO, **jarvis_extras.ler_correcoes()}
    except Exception:  # noqa: BLE001
        return texto
    for errado, certo in correcoes.items():
        if errado and errado != certo:
            texto = re.sub(rf"(?i)(?<![\w]){re.escape(errado)}(?![\w])", certo, texto)
    return texto


def eco_do_vocabulario(texto: str) -> bool:
    """O Whisper às vezes devolve a própria dica (initial_prompt) quando só ouve ruído/silêncio.
    Isso NÃO pode virar comando: descarta."""
    n = _norm(texto)
    for base in (VOCABULARIO_STT, _VOCAB_CACHE["texto"]):
        p = _norm(base)
        if p and len(n) >= 18 and (n in p or n.startswith(p[:24])):
            return True
    return False


def ajustar_vocabulario(stt) -> bool:
    """Faz toda transcrição levar o VOCABULARIO_STT como dica de grafia."""
    try:
        modelo = stt._ensure_model()  # noqa: SLF001
        original = modelo.transcribe

        def com_vocabulario(*args, **kwargs):
            kwargs.setdefault("initial_prompt", vocabulario_atual())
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
    corrigido_de = ""
    if verbo_abrir and bruto not in SITES and not achar_app(bruto):   # nome que já existe de verdade nunca é trocado
        novo = jarvis_extras.aplicar_correcao(bruto)   # "kromi" -> "chrome", só o que você já confirmou antes
        if novo != bruto:
            corrigido_de, bruto = bruto, novo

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
            # "abre o kromi" falhou e agora "abre o chrome" funcionou: pergunta se aprende (só para programas, nunca sites)
            pergunta = jarvis_extras.sugerir_correcao(bruto) if (verbo_abrir and bruto not in SITES and achar_app(bruto)) else ""
            return f"Abrindo {nome}." + (f" Entendi {corrigido_de} como {bruto}, como o senhor me ensinou." if corrigido_de else "") + pergunta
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
            # você acabou de confirmar "Você quis dizer X?": guarda para não perguntar de novo
            guardou = None
            if len(bruto.split()) <= 3 and bruto not in SITES and not achar_app(bruto) and achar_app(cmds.norm(nome_som)):
                guardou = jarvis_extras.gravar_correcao(bruto, nome_som)
            return f"Abrindo {nome_som}." + (f" Anotei que {bruto} é {nome_som}." if guardou is None and len(bruto.split()) <= 3 else "")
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
    if verbo_abrir:
        jarvis_extras.lembrar_falha(bruto)   # se o próximo "abre X" parecido funcionar, ele pergunta se aprende
    return f"Não encontrei {bruto} no seu computador." if verbo_abrir else None


MSG_SEM_RESPOSTA_EM_JOGO = "Não consegui responder agora, com o jogo aberto. Tente de novo ou use um comando."


def _jogo_agora() -> bool:
    """Jogo aberto (ou "modo jogo" ligado)? Nesse caso a IA local NÃO interpreta pedidos: ela recarregaria na placa o modelo que o jogo precisa livre."""
    try:
        return bool(jarvis_hud.jogo_aberto())
    except Exception:  # noqa: BLE001
        return False


def interpretar(texto: str, ctx: "cmds.Contexto | None" = None) -> str | None:
    """Comando de voz -> o que falar ("" = nada); None = é conversa, vai para o modelo.
    Pedido curto de ação que nenhum comando entendeu ("minimiza o negócio") NÃO vai para o modelo:
    ele inventava "já minimizei" sem ter feito nada."""
    feito = tentar_comando(texto, ctx)
    if feito is None and ctx is not None:
        ensinado = jarvis_extras.exemplo_exato(texto)   # a nuvem já traduziu esta frase 2 vezes: roda direto, sem modelo
        if ensinado and jarvis_ia.validar([ensinado])[0] and not jarvis_ia._PEDE_CONFIRMACAO.match(cmds.norm(ensinado)):
            feito = tentar_comando(ensinado, ctx)
    if feito is None and IA_INTERPRETA and ctx is not None and not _jogo_agora():
        # nenhuma regra entendeu: o modelo local traduz o pedido em comandos do catálogo e eu os executo
        feito = jarvis_ia.interpretar_com_ia(texto, ctx, lambda c: tentar_comando(c, ctx), info)
    if feito is None and cmds.parece_pedido_de_acao(cmds.Fala(texto)):
        return cmds.MSG_NAO_ENTENDI_ACAO
    return feito


def ollama_no_ar(prazo: float = 3.0) -> bool:
    """O servidor do Ollama responde em localhost:11434? (checagem direta: o OpenJarvis, se o Ollama estiver fora, troca em silêncio
    para outro motor — "using 'nim'" no log de 03/11 — e a conversa tentava ir para a nuvem da NVIDIA.)"""
    import urllib.request

    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=prazo) as r:  # noqa: S310 (localhost)
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def _ollama_em_execucao() -> bool:
    try:
        import psutil

        # o app da bandeja conta: com ele aberto e sem servidor (subindo, ou caído) abrir outro app seria uma 2ª janela do Ollama
        return any((p.info["name"] or "").lower() in ("ollama.exe", "ollama app.exe") for p in psutil.process_iter(["name"]))
    except Exception:  # noqa: BLE001
        return False


ARQ_PAUSA_OLLAMA = PASTA / "ollama-pausa.flag"   # crie este arquivo (ou use o instalador do Ollama) para o Jarvis NÃO mexer no Ollama


def ollama_sendo_atualizado() -> bool:
    """O instalador/atualizador do Ollama está rodando (ou há o arquivo de pausa): o Jarvis não sobe o `ollama serve` nessa hora, senão ele
    trava os arquivos que o instalador quer trocar (03/11: o vigia reabria o Ollama no meio da atualização)."""
    try:
        if ARQ_PAUSA_OLLAMA.exists() and time.time() - ARQ_PAUSA_OLLAMA.stat().st_mtime < 3 * 3600:
            return True
        import psutil

        for p in psutil.process_iter(["name"]):
            n = (p.info["name"] or "").lower()
            if "ollama" in n and ("setup" in n or "install" in n or "update" in n) or n in ("unins000.exe",):
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


_TRAVA_OLLAMA = threading.RLock()   # o vigia e o reinício por GPU nunca mexem no Ollama ao mesmo tempo (senão sobem dois `serve`)


def iniciar_ollama() -> bool:
    """Sobe o `ollama serve` escondido, se nenhum estiver rodando. True se tentou subir."""
    with _TRAVA_OLLAMA:
        if jarvis_par.encerrando() or _ollama_em_execucao() or ollama_sendo_atualizado():
            return False
        exe = shutil.which("ollama") or str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe")
        if not Path(exe).exists():
            return False
        app = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama app.exe"
        if jarvis_par.ativo() and app.exists() and not _jogo_agora():
            # 21/12: abrir o Jarvis abre o Ollama do mesmo jeito que o Gian o abriria (o app, com o ícone dele): assim "sair" pelo ícone do Ollama
            # fecha o Jarvis junto (jarvis_par). Com jogo aberto continua o `serve` escondido (nada de janela nova).
            info("Ollama parado; abrindo o aplicativo do Ollama...")
            jarvis_par.abrir_app(str(app), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)   # minimizado
            return True
        info("Ollama parado; iniciando 'ollama serve'...")
        subprocess.Popen([exe, "serve"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        return True


def _alvos_ollama(processos) -> tuple[list, bool]:
    """Dos processos (psutil) escolhe só os do servidor do Ollama: `ollama.exe serve`, `llama-server.exe` e `ollama app.exe`.
    Um `ollama run` aberto pelo Gian num terminal NÃO entra. Devolve (alvos, o app da bandeja estava aberto)."""
    alvos, tinha_app = [], False
    for p in processos:
        try:
            nome = (p.info.get("name") or "").lower()
            args = [a.lower() for a in (p.info.get("cmdline") or [])]
        except Exception:  # noqa: BLE001
            continue
        if nome == "ollama app.exe":
            alvos.append(p)
            tinha_app = True
        elif nome == "ollama.exe" and "serve" in args[1:]:
            alvos.append(p)
        elif nome == "llama-server.exe" and jarvis_par._e_do_ollama(p):   # noqa: SLF001 (o de outro programa, como o LM Studio, nunca)
            alvos.append(p)
    return alvos, tinha_app


def reiniciar_ollama_para_gpu() -> bool:
    """Fecha o servidor do Ollama (e o app da bandeja) e o abre de novo, para ele refazer a descoberta da GPU. Não faz nada durante
    atualização/instalação do Ollama (o instalador está trocando os arquivos). True se o Ollama voltou a responder."""
    with _TRAVA_OLLAMA:
        return _reiniciar_ollama_travado()


def _reiniciar_ollama_travado() -> bool:
    if ollama_sendo_atualizado() or jarvis_par.encerrando():
        return False
    import psutil

    jarvis_par.pausar(180.0)   # o Ollama vai sumir de propósito por alguns segundos: o vigia do par não pode achar que o Gian o fechou
    alvos, tinha_app = _alvos_ollama(psutil.process_iter(["name", "cmdline"]))
    for p in alvos:
        try:
            p.terminate()
        except Exception:  # noqa: BLE001
            pass
    _, vivos = psutil.wait_procs(alvos, timeout=8)
    for p in vivos:
        try:
            p.kill()
        except Exception:  # noqa: BLE001
            pass
    psutil.wait_procs(vivos, timeout=5)
    app = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama app.exe"
    if tinha_app and app.exists() and not _jogo_agora():   # com jogo aberto nada de janela nova: volta só o `serve` escondido
        jarvis_par.abrir_app(str(app), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    else:
        iniciar_ollama()
    fim = time.time() + 60
    while time.time() < fim:
        if ollama_no_ar():
            return True
        time.sleep(2)
    return False


def trocar_whisper_agora(transcritor) -> None:
    try:
        transcritor.acompanhar_jogo(forcar=True)
    except Exception as exc:  # noqa: BLE001
        info(f"Modo jogo: não consegui trocar o Whisper agora ({type(exc).__name__}: {exc}); troco na próxima fala.")


def _ciclo_agente_seguro(agente) -> None:
    try:
        agente._ciclo_quente()   # noqa: SLF001 (descarrega o modelo do Ollama ao abrir o jogo / recarrega ao fechar)
    except Exception as exc:  # noqa: BLE001
        info(f"Vigia do jogo: o agente não conseguiu trocar de modelo ({type(exc).__name__}: {exc}); o ciclo normal tenta de novo.")


def vigiar_jogo(transcritor, agente, jogo=None, intervalo: float = 5.0, parar: "threading.Event | None" = None) -> None:
    """Thread: a cada ~5 s vê se um jogo abriu/fechou (ou o "modo jogo" mudou) e troca o Whisper e o modelo do agente NA HORA.
    Antes disso a troca só vinha na próxima fala (Whisper) ou no ciclo de 4 min (agente): com o Cyberpunk aberto o Jarvis seguia com 1,9 GB
    de VRAM, e o jogo, que ajusta as texturas ao que sobra, ficava com 8,7 GB em vez de ~10."""
    jogo = jogo or _jogo_agora
    parar = parar or threading.Event()
    ultimo = bool(jogo())
    while not parar.wait(intervalo):
        try:
            atual = bool(jogo())
            if transcritor is not None:
                transcritor.acompanhar_jogo()   # só age se algo mudou (e a volta ao modelo grande espera 30 s)
            if atual != ultimo:
                ultimo = atual
                if agente is not None:
                    # em thread própria: o ciclo do agente pode levar ~70 s (reinício do Ollama) e o Whisper não pode esperar por ele
                    threading.Thread(target=_ciclo_agente_seguro, args=(agente,), name="vigia-jogo-agente", daemon=True).start()
        except Exception as exc:  # noqa: BLE001 (o vigia nunca morre)
            info(f"Vigia do jogo: {type(exc).__name__}: {exc}")


def vigiar_ollama() -> None:
    """Thread: a cada 45 s confere o Ollama; fora duas vezes seguidas (e sem processo dele) = sobe de novo. Evita o Jarvis ficar mudo
    para sempre porque o Ollama caiu (log de 03/11: caiu às 09:32 e o Jarvis, reaberto às 11:27, ficou sem modelo)."""
    falhas = 0
    while True:
        time.sleep(45)
        try:   # 22/12: uma exceção aqui matava o vigia para sempre (sem log)
            if ollama_no_ar():
                falhas = 0
                continue
            falhas += 1
            if falhas >= 2:
                iniciar_ollama()
                falhas = 0
        except Exception as exc:  # noqa: BLE001 (o vigia nunca morre)
            info(f"Vigia do Ollama: {type(exc).__name__}: {exc}")


def ligar_motor(jarvis, bandeja: Bandeja) -> None:
    """Conecta no Ollama; se ele não estiver rodando, tenta abrir e espera."""
    tentou_abrir = False
    inicio = time.time()
    while True:
        try:
            if not ollama_no_ar():
                raise RuntimeError("o Ollama ainda não respondeu em localhost:11434")
            jarvis._ensure_engine()  # noqa: SLF001
            return
        except Exception as exc:
            if time.time() - inicio > 300:
                raise RuntimeError(f"Ollama não respondeu em 5 minutos: {exc}") from exc
            bandeja.set("aguardando Ollama")
            jarvis_instancia.sinal_de_vida()   # esperar o Ollama (até 5 min) é progresso, não travamento
            if not tentou_abrir:
                tentou_abrir = True
                try:
                    iniciar_ollama()
                except Exception as erro:  # noqa: BLE001 (segue esperando o Ollama subir sozinho)
                    info(f"Não consegui abrir o Ollama: {type(erro).__name__}: {erro}")
            time.sleep(5)


def garantir_ollama_agora(espera: float = 25.0) -> bool:
    """Antes de uma conversa: se o Ollama caiu no meio da sessão, sobe e espera um pouco. False = continua fora (a conversa avisa,
    em vez de insistir)."""
    if ollama_no_ar():
        return True
    iniciar_ollama()
    fim = time.time() + espera
    while time.time() < fim:
        if ollama_no_ar(2.0):
            return True
        time.sleep(1.5)
    return False


# ------------------------------------------------------------------ main
def ligar_registro_de_falha(arquivo: Path | None = None) -> bool:
    """Falha fatal do Python/biblioteca nativa (13/11: abort no ctranslate2 sem nenhuma linha no log): grava a pilha de TODAS as threads em
    jarvis-falha.log (só nomes de arquivo e linha do código; nenhum texto seu). O arquivo é reaberto limpo se passar de 200 KB."""
    import faulthandler

    destino = arquivo or (PASTA / "jarvis-falha.log")
    try:
        if _FALHA["arq"] is not None:   # chamada repetida no mesmo processo: solta o arquivo anterior (no Windows um arquivo aberto não pode ser apagado)
            faulthandler.disable()
            _FALHA["arq"].close()
            _FALHA["arq"] = None
        if destino.exists() and destino.stat().st_size > 200_000:
            destino.unlink()
        _FALHA["arq"] = open(destino, "a", buffering=1, encoding="utf-8")   # fica aberto: o faulthandler precisa do arquivo até o fim
        _FALHA["arq"].write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} Jarvis iniciado (pid {os.getpid()}) =====\n")
        faulthandler.enable(file=_FALHA["arq"], all_threads=True)
        return True
    except Exception:  # noqa: BLE001 (sem esse registro o Jarvis funciona igual)
        return False


_FALHA: dict = {"arq": None}


def main() -> int:
    modo_bandeja = "--bandeja" in sys.argv
    PASTA.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("PYTHONUTF8", "1")
    ligar_registro_de_falha()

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

    try:   # 30/11: cadeia de um Jarvis que morreu (launcher preso) é limpa antes de tudo
        jarvis_instancia.limpar_orfaos(info)
    except Exception:  # noqa: BLE001
        pass
    if not instancia_unica():
        try:
            acao, dono = jarvis_instancia.resolver(info)
        except Exception:  # noqa: BLE001
            acao, dono = "avisou", {}
        if acao == "avisou":
            info(f"O Jarvis já está aberto ({jarvis_instancia.descricao(dono) or 'veja o ícone perto do relógio'}). Não abro outro.")
            return 0
        info("O Jarvis anterior estava travado: encerrei e assumi.")
        if not instancia_unica():
            info("Não consegui assumir: o Jarvis anterior ainda segura o microfone.")
            return 0
    jarvis_instancia.registrar()
    jarvis_chamada.VIDA["fn"] = jarvis_instancia.sinal_de_vida   # 22/12: o batimento só renova se o laço principal andar
    if jarvis_par.ativo():
        jarvis_par.minimizar_app_recente()   # o Ollama aberto pelo atalho ao mesmo tempo que o Jarvis: a janela dele não fica na frente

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
        jarvis_instancia.sinal_de_vida()
        jarvis = Jarvis()
        cfg = jarvis.config
        sessao = VoiceSession(cfg)
        stt = sessao.get_stt_backend()
        if stt is None:
            raise RuntimeError("reconhecimento de voz indisponível")
        if sessao.get_tts_backend() is None:
            raise RuntimeError("voz (Kokoro) indisponível")
        idioma = sessao.get_stt_language()
        try:   # ANTES do Whisper: com o modo jogo ligado ele já carrega o modelo pequeno (sem o pico de 1,9 GB e sem 10 s de carga à toa)
            if jarvis_hud.carregar_modo_jogo():
                info("Modo jogo estava ligado (há menos de 6 h): continuo leve. Diga \"Jarvis, modo normal\" para voltar.")
            elif jarvis_hud.MODO_JOGO.get("expirou"):
                info("O modo jogo tinha ficado ligado de antes (mais de 6 h): voltei ao modo normal.")
        except Exception:  # noqa: BLE001
            pass
        transcritor = jarvis_stt.Transcritor(
            prompt=VOCABULARIO_STT, modelo=STT_MODELO, device=STT_DEVICE,
            jogo_aberto=jarvis_hud.jogo_aberto, arquivo_log=ARQUIVO_JARVIS_LOG, info=info,
            jogo_gpu=os.environ.get("JARVIS_STT_JOGO", "gpu").strip().lower() != "cpu")
        jarvis_instancia.sinal_de_vida()   # 22/12: cada etapa da partida conta como progresso (boot lento não vira "travado")
        try:
            transcritor.carregar()  # uma vez só, aqui; os comandos reaproveitam o modelo
        except Exception as exc:
            info(f"faster-whisper próprio indisponível ({exc}); usando o reconhecimento do OpenJarvis.")
            transcritor = None
            ajustar_vocabulario(stt)
        modelo_ia = cfg.intelligence.default_model

        def modelo_do_momento() -> str:
            """Em jogo (ou modo jogo) o modelo de 9 GB NÃO pode voltar à placa: 14/11 uma conversa simples o carregou com o Rainbow Six aberto e
            travou o PC por ~70 s. Em jogo qualquer pedido ao modelo usa o leve (2,7 GB)."""
            return jarvis_agente.MODELO_LEVE if _jogo_agora() else modelo_ia

        ligar_motor(jarvis, bandeja)
        motor = jarvis._engine  # noqa: SLF001
        jarvis_instancia.sinal_de_vida()
        wakeword = carregar_wakeword()
        jarvis_instancia.sinal_de_vida()
        voz_kokoro = carregar_voz_nova()
        jarvis_instancia.sinal_de_vida()
        info(f"{len(apps_instalados())} programas do Menu Iniciar disponíveis por voz.")
        # um app do Menu Iniciar com o mesmo nome tem prioridade sobre um jogo parecido
        cmds.jarvis_otimizar.APP_EXISTE = lambda alvo: _norm(alvo) in apps_instalados()
    except Exception as exc:
        info(f"ERRO ao iniciar: {exc}")
        bandeja.set("erro (veja o log)")
        try:   # 22/12: antes o batimento seguia 1 h dizendo "saudável" e o atalho só mostrava "já está aberto". O arquivo FICA (com o PID):
            jarvis_instancia.parar_batimento()   # em ~90 s vira "travado" e o atalho encerra este processo e abre outro
        except Exception:  # noqa: BLE001
            pass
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

        def mostrar(amostras, sr) -> None:
            try:
                bandeja.hud.falando(jarvis_hud.envelope_amostras(amostras, sr))
            except Exception:
                pass

        if len(texto) > LIMITE_PEDACO_FALA:   # texto longo (leitura da seleção): fala por pedaços, o 1º começa logo
            PARAR_FALA.clear()   # zera UMA vez no começo; entre pedaços um "para" (voz ou celular) fica valendo
            falar_em_pedacos(texto, voz_kokoro.gerar, lambda a, s: tocar_amostras(a, s, limpar=False), PARAR_FALA, mostrar)
            return True
        amostras, sr = voz_kokoro.gerar(texto)
        mostrar(amostras, sr)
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
        tocar_wav_com_prazo(play_wav, resultado.audio, resultado.sample_rate,
                            _duracao_wav(resultado.audio, resultado.sample_rate) + 5.0)
        return True

    def falar(texto: str) -> None:
        try:
            if time.time() >= cmds.PRIVADO["ate"]:   # mensagem do WhatsApp lida em voz alta NÃO é copiada para o feed do app
                jarvis_remoto.registrar("jarvis", texto, origem="pc")   # o app no celular mostra o que o Jarvis fala no PC
        except Exception:  # noqa: BLE001
            pass
        with FALA_LOCK:  # lembretes falam de outra thread
            anterior = bandeja.estado
            bandeja.set("falando")
            try:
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
            finally:
                if threading.current_thread() is threading.main_thread():   # fala de timer/lembrete/celular (outra thread) NÃO conta: "para" depois dela é pausar a música
                    cmds.FALA_RECENTE["fim"] = time.time()   # ("Parar" logo depois disto é para o Jarvis se calar, não para pausar a música)
                # Timer/lembrete/celular falam de OUTRA thread e o laço principal não volta a mexer no indicador: em 03/11 o timer falou
                # às 22:19 e o ícone ficou em "falando" por 14 min (parecia travado). Só desfaz se ninguém mudou o estado nesse meio-tempo.
                if threading.current_thread() is not threading.main_thread() and bandeja.estado == "falando":
                    bandeja.set(anterior if anterior != "falando" else "aguardando")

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
        return corrigir_fala(transcrever_com_reserva(
            transcritor, stt, audio, idioma, lambda m: console.print(_terminal_safe_text(m))))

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
                depurar=depurar_chamada, continuar_em_jogo=VOZ_EM_JOGO, manter_aberto=True,
                ao_ruido=lambda nivel: notificar("Jarvis não consegue te ouvir", f"O microfone está com ruído muito alto (nível {nivel}). Verifique o headset: desligue e ligue, troque a porta USB ou veja a bateria."))
            if resto is not None:
                return resto
            info("Jogo aberto: a escuta por voz parou; uso o detector \"Hey Jarvis\" enquanto durar a partida.")
        bandeja.hud.modo = "detector"   # indicador na tela: H (aqui é preciso dizer "Hey Jarvis")
        esperar_hey_jarvis(wakeword, confirmar_chamada)
        return ""

    def gravar_fala_agora(espera: float, silencio: float, usar_sessao: bool = False, descartar: int = 2) -> bytes | None:
        """Grava o que você fala com o limite adaptativo (jarvis_chamada.gravar_fala). None = ninguém falou. Com usar_sessao, continua no MESMO
        microfone que acabou de ouvir o "Jarvis" (nada do que você disse logo depois do nome se perde). Se o microfone não abrir desse jeito,
        cai no gravador do OpenJarvis (limite fixo), como era antes."""
        sessao = jarvis_chamada.tomar_sessao() if usar_sessao else None
        if not usar_sessao:
            jarvis_chamada.fechar_sessao()   # sessão esquecida de uma chamada anterior
        try:
            import queue as _q
            parar = threading.Event()
            if sessao is not None:
                fila = sessao[0]
            else:
                fila = _q.Queue()

            def fonte():
                while not parar.is_set():
                    jarvis_instancia.sinal_de_vida()
                    try:
                        yield fila.get(timeout=2.0)
                    except _q.Empty:
                        return   # microfone parou de entregar áudio: encerra a gravação

            def gravar() -> bytes | None:
                try:
                    return jarvis_chamada.gravar_fala(fonte(), espera_inicio=espera, silencio_fim=silencio, ganho=lambda: GANHO, descartar=descartar,
                                                      piso_inicial=jarvis_chamada._MEMORIA["piso"], sinal=bandeja.hud.sinal)  # noqa: SLF001
                finally:
                    parar.set()

            if sessao is not None:
                try:
                    return gravar()
                finally:
                    jarvis_chamada.fechar_sessao()
            with sd.InputStream(samplerate=TAXA, channels=1, dtype="int16", blocksize=BLOCO,
                                callback=lambda indata, frames, tempo, status: fila.put(indata[:, 0].copy())):
                return gravar()
        except Exception as exc:  # noqa: BLE001
            jarvis_chamada.fechar_sessao()
            info(f"Gravação adaptativa indisponível ({type(exc).__name__}); uso o gravador padrão.")
            return record_until_silence(silence_seconds=silencio, startup_silence_seconds=espera)

    def sinalizar_ouvindo(direto: str) -> bool:
        """O bipe de "estou ouvindo". Devolve True se PULOU o bipe porque você já estava falando (a gravação então não descarta o começo)."""
        if not direto and MODO_ATIVACAO == "voz" and jarvis_chamada.sessao_aberta() and jarvis_chamada.ja_esta_falando(lambda: GANHO):
            info("Já está falando depois do nome: sem bipe, gravo direto.")
            return True
        bip_ouvindo()
        if not direto and jarvis_chamada.sessao_aberta():
            jarvis_chamada.esvaziar_fila()   # o bipe (e o silêncio antes dele) não são fala
        return False

    def ouvir() -> str:
        """Grava e transcreve (usado nas confirmações por voz)."""
        bandeja.set("ouvindo")
        try:
            audio = gravar_fala_agora(ESPERA_PRIMEIRA, PAUSA_FIM_FALA)
            if audio is None:
                return ""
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
        r = gerar_com_prazo(motor, msgs, modelo_do_momento(),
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
    threading.Thread(target=vigiar_ollama, name="vigia-ollama", daemon=True).start()
    if jarvis_par.ativo():   # 21/12: o Ollama fechado fecha o Jarvis (JARVIS_PAR_OLLAMA=0 desliga)
        threading.Thread(target=jarvis_par.vigiar, kwargs={"ao_fechar": lambda: bandeja._sair(None, None), "info": info,   # noqa: SLF001
                                                           "ocupado": ollama_sendo_atualizado}, name="vigia-par-ollama", daemon=True).start()

    def log_agente(msg: str) -> None:
        info(msg)
        jarvis_agente.anotar(ARQUIVO_JARVIS_LOG, msg)

    # agente com ferramentas (nanobot): responde a conversa e junta várias ações; carrega em segundo plano
    # ctx_da_vez: num pedido vindo do celular, as confirmações "sim ou não" aparecem no app em vez de serem faladas no PC
    agente = jarvis_agente.Agente(
        executar=lambda c: jarvis_agente.executar_comando(c, jarvis_remoto.ctx_da_vez(ctx), lambda x: tentar_comando(x, jarvis_remoto.ctx_da_vez(ctx)),
                                                          log_agente, agente.fala_atual),
        pesquisar=lambda p: jarvis_agente.pesquisar_na_web(p, jarvis_remoto.ctx_da_vez(ctx), log_agente, agente.fala_atual),
        jogo_aberto=jarvis_hud.jogo_aberto, log=log_agente, reiniciar_ollama=reiniciar_ollama_para_gpu)
    bandeja.agente = agente

    def aplicar_modo_jogo_agora() -> None:
        """"Modo jogo"/"modo normal" (voz ou menu): o modelo do agente E o Whisper saem da placa (ou voltam) já, cada um na sua thread
        (o Whisper antes só trocava na próxima fala, e o Whisper grande segurava ~1,9 GB de VRAM o tempo todo)."""
        threading.Thread(target=agente._ciclo_quente, args=(True,), name="modo-jogo-agente", daemon=True).start()  # noqa: SLF001
        if transcritor is not None:
            threading.Thread(target=trocar_whisper_agora, args=(transcritor,), name="modo-jogo-whisper", daemon=True).start()

        bandeja._atualizar_menu()   # noqa: SLF001 (a marca do item "Modo jogo" acompanha o estado, também quando vem da voz)

    cmds.GANCHO_MODO_JOGO["aplicar"] = aplicar_modo_jogo_agora
    threading.Thread(target=vigiar_jogo, args=(transcritor, agente), name="vigia-jogo", daemon=True).start()
    bandeja._atualizar_menu()   # noqa: SLF001 (estado salvo já carregado: o menu nasce com a marca certa)
    jarvis_extras.GANCHO_AGENTE["sensibilidade"] = mudar_sensibilidade
    jarvis_extras.GANCHO_AGENTE["executar"] = lambda frase, cx: tentar_comando(frase, cx)   # passos dos atalhos de voz
    cmds.ACAO_EXEC["fn"] = lambda comando, cx: tentar_comando(comando, cx)   # ações agendadas ("abre o chrome às 8h")

    def responder_remoto(texto: str, ctx_r) -> str:
        """Pedido vindo do celular: os mesmos comandos de voz e, se nenhum servir, o agente/conversa (como no microfone)."""
        recusa = pedido_remoto_bloqueado(texto)
        if recusa:
            info("Celular: pedido recusado por segurança (digitar/teclas/desligar/executar/área de transferência).")
            return recusa
        cmds.nova_rodada()
        try:
            feito = interpretar(texto, ctx_r)
        except cmds.BloqueadoNoCelular:
            info("Celular: ação recusada por segurança (só pela voz no PC).")
            return cmds.MSG_SO_NO_PC
        if feito is not None:
            cmds.registrar_troca(texto, feito)
            return feito
        resposta = None
        if agente.disponivel():
            try:
                with jarvis_remoto.LOCK_AGENTE:
                    resposta = agente.perguntar(texto).texto
            except Exception as exc:  # noqa: BLE001
                log_agente(f"Agente (celular): falhou ({type(exc).__name__}); uso a conversa simples.")
        if resposta is None:
            msgs = [Message(role=Role.SYSTEM, content=f"{sistema} {cmds.data_hora_prompt()} {cmds.memoria_prompt()}"), Message(role=Role.USER, content=texto)]
            resultado = gerar_com_prazo(motor, msgs, modelo_do_momento(), cfg.intelligence.temperature, cfg.intelligence.max_tokens, TIMEOUT_CONVERSA)
            resposta = (resultado.get("content") or "").strip()
        return limpar_para_fala(re.sub(r"<think>.*?</think>", "", resposta, flags=re.S).strip()) or "Não sei responder isso."

    jarvis_remoto.PROCESSADOR.update(fn=responder_remoto, parar=PARAR_FALA.set,
                                     pausar=lambda: PAUSADO.clear() if PAUSADO.is_set() else PAUSADO.set())
    jarvis_base.GANCHO_PAINEL["mostrar"] = jarvis_remoto.mostrar_codigo   # "me mostra o script" pedido do celular vai para o painel do app
    bandeja.ctx_pc = ctx
    jarvis_remoto.iniciar(ctx)
    jarvis_extras.GANCHO_AGENTE["definir"] = agente.definir_modo
    jarvis_extras.GANCHO_AGENTE["ler"] = lambda: (
        f"O agente está em modo {jarvis_agente.NOMES_MODO[agente.modo]}."
        + ("" if agente.nuvem else " Não há chave da nuvem configurada."))
    if agente.ligado:
        threading.Thread(target=agente.iniciar, name="agente-partida", daemon=True).start()

    def _iniciar_aprendizado() -> None:
        """Semente inicial (uma vez), limpeza de traces velhos, releitura dos traces e espelho SOUL/USER/MEMORY.md do OpenJarvis."""
        try:
            r = jarvis_aprender.semear(jarvis_extras.validar_para_aprendizado, jarvis_extras.existentes_para_aprendizado)
            if not r.get("ja_feita"):
                log_agente(f"Aprendizado: semente inicial aplicada ({r['novos']} frases novas; {r['pulados']} puladas por já existirem).")
            jarvis_traces.purgar()
            jarvis_aprender.minerar(jarvis_extras.validar_para_aprendizado, jarvis_extras.existentes_para_aprendizado)
            jarvis_extras.espelhar_persona()
        except Exception as exc:  # noqa: BLE001 (o aprendizado nunca atrapalha a partida)
            log_agente(f"Aprendizado: não iniciou ({type(exc).__name__}: {_terminal_safe_text(exc)}).")
    threading.Thread(target=_iniciar_aprendizado, name="aprendizado-partida", daemon=True).start()

    console.print("\nPronto! Diga " + ("\"Jarvis\" (ou \"Jarvis, abre o chrome\" de uma vez). " if MODO_ATIVACAO == "voz"
                                  else "\"Hey Jarvis\" (pronúncia em inglês: rêi djárvis). ")
                  + ("Use o ícone perto do relógio para pausar ou sair.\n" if modo_bandeja
                     else "Ctrl+C para sair.\n"))
    try:   # 22/12: sem voz nenhuma (dispositivo de saída sumiu) o Jarvis não cai na partida: segue ouvindo
        falar("Pronto. É só me chamar.")
    except Exception as exc:  # noqa: BLE001
        info(f"Não consegui falar o \"Pronto\" ({type(exc).__name__}); sigo ouvindo.")

    seguir = False
    chamadas_no_meio = 0
    seguidas = 0  # retomadas sem "Hey Jarvis" desde a última vez que me chamaram
    erros_seguidos = 0   # 22/12: erros seguidos do laço (microfone); no 3º o PortAudio é reiniciado
    while True:
        jarvis_instancia.sinal_de_vida()
        try:
            direto = ""
            pulou_bipe = False
            if not seguir:
                seguidas = 0
                bandeja.set("pausado" if PAUSADO.is_set() else "aguardando")
                console.print("Aguardando \"Jarvis\"..." if MODO_ATIVACAO == "voz" else "Aguardando \"Hey Jarvis\"...")
                direto = aguardar_chamada()
                erros_seguidos = 0   # o microfone funcionou: os erros "seguidos" recomeçam do zero
                pulou_bipe = sinalizar_ouvindo(direto)
            else:
                seguidas += 1
            bandeja.set("ouvindo")
            console.print("Ouvindo... (fale agora)" if not seguir else
                          f"Ouvindo a continuação ({seguidas}/{MAX_SEGUIDAS})...")
            t_inicio = time.time()
            if direto:   # "Jarvis, abre o chrome" dito de uma vez: o comando já veio junto com o nome
                texto, t_gravou = direto, time.time()
            else:
                audio = gravar_fala_agora(ESPERA_SEGUIDA if seguir else ESPERA_PRIMEIRA, PAUSA_FIM_FALA, usar_sessao=not seguir,
                                          descartar=0 if (not seguir and pulou_bipe) else 2)
                t_gravou = time.time()
                try:
                    texto = transcrever_audio(audio) if audio is not None else ""   # ninguém falou: nada para transcrever
                except Exception as exc:
                    console.print(f"Erro ao transcrever: {_terminal_safe_text(exc)}")
                    texto = ""
            t_transcreveu = time.time()
            if len(texto) < 2:
                if not seguir and not direto:   # 22/12: o log não dizia por que a chamada não virou comando
                    info("Chamada sem comando: " + ("ninguém falou depois do nome." if audio is None else
                                                    f"gravei {t_gravou - t_inicio:.1f} s, mas o Whisper não entendeu nada."))
                if not seguir:
                    bip(440)
                seguir = False
                continue

            console.print(f"Você: {_terminal_safe_text(texto)}")
            erros_seguidos = 0
            jarvis_remoto.registrar("voce", texto, origem="pc")
            if eh_so_chamada(texto) and chamadas_no_meio < 3:
                # disse "Hey Jarvis" durante a continuação: é uma chamada, não uma pergunta ao modelo
                chamadas_no_meio += 1
                bip_ouvindo()
                console.print("Chamado no meio da conversa: pode falar o comando.")
                seguir, seguidas = True, max(0, seguidas - 1)
                continue
            chamadas_no_meio = 0
            if quer_fechar_tudo(texto):
                info("Pedido por voz: fechar o Jarvis e o Ollama.")
                falar("Fechando o Jarvis e o Ollama. Até mais, senhor.")
                bandeja._sair(None, None)   # noqa: SLF001 (fecha o Ollama e termina o processo)
                return 0
            if quer_sair(texto):
                if modo_bandeja:
                    PAUSADO.set()
                    falar("Ok, pausei. Para voltar, use o ícone perto do relógio.")
                    seguir = False
                    continue
                falar("Até mais!")
                return 0

            try:   # "não, errado" logo depois de uma resposta corrige a rodada anterior (aprendizado); sim/não de pergunta pendente não conta
                if not jarvis_extras._PENDENTE.get("tipo"):   # noqa: SLF001
                    _sinal = jarvis_traces.sinal_do_usuario(texto)
                    if _sinal:
                        log_agente(f"Aprendizado: entendi como {_sinal} da resposta anterior.")
            except Exception:  # noqa: BLE001
                pass
            cmds.nova_rodada()   # 30/11: confirmações e falhas do agente contam POR PEDIDO (uma pergunta só; depois de um "não", para)
            _marca_antes = cmds.marca_privada()
            try:
                feito = interpretar(texto, ctx)
            except Exception as exc:
                feito = f"Não consegui fazer isso: {exc}"
            if feito is not None:
                _vista = cmds.TEXTO_PRIVADO_OMITIDO if (feito and cmds.ficou_privado(_marca_antes)) else (_terminal_safe_text(jarvis_agente._resumo_log(feito, 400)) or '(feito, sem fala)')
                console.print(f"Jarvis (comando): {_vista}\n")
                if feito:
                    cmds.registrar_troca(texto, feito)   # o próximo pedido ("e como arruma?") sabe do que se falou, mesmo chamando de novo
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

            if _jogo_agora() and cmds.parece_comando_de_midia(cmds.Fala(texto)):
                console.print(f"Jarvis (comando de vídeo não entendido): {texto!r}\n")
                falar(cmds.MSG_NAO_ENTENDI_MIDIA)
                console.print(f"⏱ gravação {t_gravou - t_inicio:.1f}s | transcrição {t_transcreveu - t_gravou:.1f}s | ação e fala {time.time() - t_transcreveu:.1f}s")
                seguir = pode_seguir(seguidas)   # repete na hora, sem "Hey Jarvis"
                continue
            bandeja.set("pensando")
            resposta = None
            if agente.disponivel():
                # etapa 3: o nanobot conversa e usa as ferramentas; qualquer falha cai na conversa simples abaixo
                _marca_ag = cmds.marca_privada()
                jarvis_traces.iniciar_rodada()
                try:
                    with jarvis_remoto.LOCK_AGENTE:   # voz e celular não conversam com o agente ao mesmo tempo
                        r_agente = agente.perguntar(texto)
                    resposta = r_agente.texto
                    log_agente(jarvis_agente.linha_de_log(r_agente))
                    try:   # trace local da rodada (nada com jogo aberto, texto privado, WhatsApp ou dado sensível) + reaprendizado em segundo plano
                        if jarvis_traces.fechar_rodada(texto, resposta, acoes_ok=r_agente.acoes_ok, negativa=r_agente.negativa, preset=r_agente.preset,
                                                       modelo=r_agente.modelo, segundos=r_agente.segundos, privado=cmds.ficou_privado(_marca_ag),
                                                       jogo=bool(_jogo_agora())):
                            jarvis_aprender.depois_da_rodada(jarvis_extras.validar_para_aprendizado, jarvis_extras.existentes_para_aprendizado, log_agente)
                    except Exception:  # noqa: BLE001
                        pass
                except Exception as exc:
                    log_agente(f"Agente: falhou ({type(exc).__name__}: {_terminal_safe_text(exc)}); uso a conversa simples.")
            if resposta is None and _jogo_agora():
                # a nuvem e o modelo leve não responderam e há jogo aberto: NÃO cai no modelo grande (ele travou o PC em 14/11)
                console.print("Jarvis: (com jogo aberto, sem resposta da nuvem nem do modelo leve)\n")
                falar(MSG_SEM_RESPOSTA_EM_JOGO)
                seguir = pode_seguir(seguidas)
                continue
            if resposta is None and not garantir_ollama_agora():
                falar("O modelo local está fora do ar. Já tentei reiniciar; tente de novo em um minuto.")
                seguir = False
                continue
            if resposta is None:
                mensagens = [Message(role=Role.SYSTEM, content=f"{sistema} {cmds.data_hora_prompt()} {cmds.memoria_prompt()} {cmds.contexto_recente_prompt()} {cmds.lembretes_prompt()}"), *historico,
                             Message(role=Role.USER, content=texto)]
                try:
                    resultado = gerar_com_prazo(motor, mensagens, modelo_do_momento(), cfg.intelligence.temperature,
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
            _pergunta = jarvis_extras.pergunta_pos()   # "Quer que eu guarde que X quer dizer Y?": depois da resposta, o Gian diz sim ou não
            if _pergunta:
                falar(_pergunta)
                seguir = CONVERSA_SEGUIDA and seguidas <= MAX_SEGUIDAS   # uma rodada a mais que o normal, só para responder sim/não; nunca ilimitado
            else:
                seguir = pode_seguir(seguidas)
        except KeyboardInterrupt:
            jarvis_chamada.fechar_sessao()
            raise
        except Exception as exc:  # microfone desconectado etc.: não morre
            jarvis_chamada.fechar_sessao()   # um erro entre o "Jarvis" e a gravação (ex.: o bipe) não deixa o microfone aberto
            console.print(f"Erro: {_terminal_safe_text(exc)}")
            bandeja.set("erro (tentando de novo)")
            seguir = False
            erros_seguidos += 1
            if erros_seguidos >= 3:   # 22/12: headset trocado de porta/religado: o PortAudio guarda a lista velha de dispositivos
                erros_seguidos = 0
                reiniciar_audio()
            time.sleep(5)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nAté mais!")
        sys.exit(0)
